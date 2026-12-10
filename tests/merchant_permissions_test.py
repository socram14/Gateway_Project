#!/usr/bin/env python3
"""Integration tests for the W11D4 Merchant Transaction Permissions assignment.

Run from the gateway project root, for example:
    python3 tests/merchant_permissions_test.py \
        --gateway ./build/gateway --db ./payments.sqlite

The script creates a temporary SQLite backup, starts an instrumented synthetic
ISO8583 authorizer and the gateway, and executes ten test cases. The temporary
database and gateway log are retained for evidence. The original database is never modified.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional, Tuple

FIELD_WIDTHS = {2: 19, 3: 6, 4: 12, 11: 6, 13: 4, 37: 12, 39: 2, 42: 15, 49: 3}


def available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def read_exact(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError("connection closed while reading ISO8583 frame")
        data.extend(chunk)
    return bytes(data)


def receive_frame(sock: socket.socket) -> bytes:
    size = int.from_bytes(read_exact(sock, 2), "big")
    if size <= 0:
        raise ValueError("invalid empty ISO8583 frame")
    return read_exact(sock, size)


def send_frame(sock: socket.socket, payload: bytes) -> None:
    sock.sendall(len(payload).to_bytes(2, "big") + payload)


def encode(mti: str, fields: Dict[int, str]) -> bytes:
    bitmap = sum(1 << (64 - de) for de in fields)
    payload = mti + f"{bitmap:016X}"
    for de, value in sorted(fields.items()):
        if de not in FIELD_WIDTHS:
            raise ValueError(f"unsupported DE{de}")
        if de == 2:
            if len(value) > FIELD_WIDTHS[de]:
                raise ValueError("DE2 too long")
            payload += f"{len(value):02d}"
        elif len(value) != FIELD_WIDTHS[de]:
            raise ValueError(f"DE{de} must contain {FIELD_WIDTHS[de]} characters")
        payload += value
    return payload.encode("ascii")


def decode(payload: bytes) -> Tuple[str, Dict[int, str]]:
    text = payload.decode("ascii")
    if len(text) < 20:
        raise ValueError("ISO8583 payload shorter than MTI and bitmap")
    bitmap = int(text[4:20], 16)
    pos = 20
    fields: Dict[int, str] = {}
    for de in range(1, 65):
        if bitmap & (1 << (64 - de)):
            if de not in FIELD_WIDTHS:
                raise ValueError(f"unsupported lab field DE{de}")
            if de == 2:
                width = int(text[pos:pos + 2])
                pos += 2
            else:
                width = FIELD_WIDTHS[de]
            fields[de] = text[pos:pos + width]
            if len(fields[de]) != width:
                raise ValueError(f"truncated DE{de}")
            pos += width
    if pos != len(text):
        raise ValueError("trailing bytes in ISO8583 payload")
    return text[:4], fields


class AuthorizerState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.received = []

    def record(self, mti: str, fields: Dict[int, str]) -> None:
        with self.lock:
            self.received.append((mti, dict(fields)))

    def count(self) -> int:
        with self.lock:
            return len(self.received)


class AuthorizerHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(10)
        while True:
            try:
                request_mti, fields = decode(receive_frame(self.request))
                self.server.state.record(request_mti, fields)
                response_mti = request_mti[:2] + str(int(request_mti[2]) + 1) + request_mti[3:]
                response_fields = {de: fields[de] for de in (11, 13, 37) if de in fields}
                response_fields[39] = "00"
                send_frame(self.request, encode(response_mti, response_fields))
            except (EOFError, OSError, ValueError):
                return


class AuthorizerServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler, state):
        super().__init__(address, handler)
        self.state = state


@dataclass
class TestResult:
    name: str
    passed: bool
    detail: str


class MerchantPermissionsTests:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.project_root = Path.cwd()
        self.gateway = Path(args.gateway).resolve()
        self.source_db = Path(args.db).resolve()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="merchant_permissions_test_"))
        self.test_db = self.temp_dir / "payments_test.sqlite"
        self.gateway_log = self.temp_dir / "gateway.log"
        self.gateway_output = None
        self.gateway_process: Optional[subprocess.Popen] = None
        self.gateway_log_handle = None
        self.authorizer_state = AuthorizerState()
        self.authorizer_port = available_port()
        self.gateway_port = available_port()
        while self.gateway_port == self.authorizer_port:
            self.gateway_port = available_port()
        self.authorizer = AuthorizerServer(
            ("127.0.0.1", self.authorizer_port), AuthorizerHandler, self.authorizer_state
        )
        self.authorizer_thread = threading.Thread(target=self.authorizer.serve_forever, daemon=True)
        self.results = []
        self.sequence = 100001

    def create_database_copy(self) -> None:
        if not self.source_db.is_file():
            raise FileNotFoundError(f"database not found: {self.source_db}")
        source = sqlite3.connect(str(self.source_db))
        destination = sqlite3.connect(str(self.test_db))
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        with sqlite3.connect(str(self.test_db)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "merchant_permissions" not in tables:
                raise RuntimeError("merchant_permissions table is missing from the supplied database")
            if "authorized_merchants" not in tables:
                raise RuntimeError("authorized_merchants table is missing from the supplied database")
            # Establish the intended initial state for the dynamic permission test.
            db.execute(
                "DELETE FROM merchant_permissions WHERE merchant_ref=? AND transaction_type=?",
                ("MERCHANT0000003", "020020"),
            )
            db.commit()

    def start_services(self) -> None:
        self.authorizer_thread.start()
        self.gateway_log_handle = open(self.gateway_log, "w", encoding="utf-8")
        env = os.environ.copy()
        env["ISO8583_DB_PATH"] = str(self.test_db)
        listen = f"127.0.0.1:{self.gateway_port}"
        target = f"127.0.0.1:{self.authorizer_port}"
        self.gateway_process = subprocess.Popen(
            [str(self.gateway), listen, target],
            cwd=str(self.project_root),
            env=env,
            stdout=self.gateway_log_handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.wait_for_gateway()

    def wait_for_gateway(self) -> None:
        deadline = time.monotonic() + 10
        last_error = None
        while time.monotonic() < deadline:
            if self.gateway_process and self.gateway_process.poll() is not None:
                raise RuntimeError(f"gateway exited during startup; see {self.gateway_log}")
            try:
                with socket.create_connection(("127.0.0.1", self.gateway_port), timeout=0.3):
                    return
            except OSError as error:
                last_error = error
                time.sleep(0.1)
        raise RuntimeError(f"gateway did not listen on port {self.gateway_port}: {last_error}")

    def next_ids(self) -> Tuple[str, str]:
        self.sequence += 1
        return f"{self.sequence % 1000000:06d}", f"{self.sequence:012d}"

    def send_transaction(self, mti: str, de3: Optional[str], merchant: Optional[str]) -> Tuple[str, Dict[int, str]]:
        stan, rrn = self.next_ids()
        fields: Dict[int, str] = {
            11: stan,
            13: datetime.now(timezone.utc).strftime("%m%d"),
            37: rrn,
        }
        if mti != "0800":
            fields.update({
                2: "4111111111111111",
                3: de3 or "000000",
                4: "000000000500",
                42: merchant or "MERCHANT0000003",
                49: "566",
            })
        payload = encode(mti, fields)
        with socket.create_connection(("127.0.0.1", self.gateway_port), timeout=5) as sock:
            sock.settimeout(5)
            send_frame(sock, payload)
            response_mti, response_fields = decode(receive_frame(sock))
        return response_mti, response_fields

    def check(self, name: str, expected_mti: str, expected_code: str,
              request_mti: str, de3: Optional[str], merchant: Optional[str],
              forwarded: bool) -> None:
        before = self.authorizer_state.count()
        response_mti, fields = self.send_transaction(request_mti, de3, merchant)
        after = self.authorizer_state.count()
        expected_forward_count = 1 if forwarded else 0
        actual_forward_count = after - before
        ok = response_mti == expected_mti and fields.get(39) == expected_code
        ok = ok and actual_forward_count == expected_forward_count
        detail = (
            f"response MTI={response_mti}, DE39={fields.get(39, '-')}; "
            f"authorizer requests={actual_forward_count} (expected {expected_forward_count})"
        )

        # Financial request cases also verify that the final outcome was persisted.
        if request_mti in ("0100", "0200") and merchant:
            try:
                with sqlite3.connect(str(self.test_db)) as db:
                    columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
                    required = {"stan", "rrn", "merchant_ref", "status", "outcome_code"}
                    if required.issubset(columns):
                        row = db.execute(
                            "SELECT status, outcome_code FROM transactions "
                            "WHERE stan=? AND rrn=? AND merchant_ref=? ORDER BY rowid DESC LIMIT 1",
                            (fields.get(11), fields.get(37), merchant),
                        ).fetchone()
                        expected_status = "APPROVED" if expected_code == "00" else "DECLINED"
                        persisted = row is not None and row[0] == expected_status and str(row[1]) == expected_code
                        ok = ok and persisted
                        detail += f"; persisted={row} (expected {expected_status}|{expected_code})"
                    else:
                        ok = False
                        detail += f"; transactions table missing columns {sorted(required - columns)}"
            except sqlite3.Error as error:
                ok = False
                detail += f"; persistence query error: {error}"
        self.results.append(TestResult(name, ok, detail))

    def check_persistence(self, name: str, stan: str, rrn: str,
                          merchant: str, expected_status: str, expected_code: str) -> None:
        with sqlite3.connect(str(self.test_db)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(transactions)")}
            required = {"stan", "rrn", "merchant_ref", "status", "outcome_code"}
            if not required.issubset(columns):
                self.results.append(TestResult(
                    name, False,
                    f"transactions table does not expose expected columns: {sorted(required - columns)}",
                ))
                return
            row = db.execute(
                "SELECT status, outcome_code FROM transactions "
                "WHERE stan=? AND rrn=? AND merchant_ref=? ORDER BY rowid DESC LIMIT 1",
                (stan, rrn, merchant),
            ).fetchone()
        ok = row is not None and row[0] == expected_status and str(row[1]) == expected_code
        self.results.append(TestResult(
            name, ok,
            f"database row={row}; expected status={expected_status}, outcome_code={expected_code}",
        ))

    def run_cases(self) -> None:
        # TC01 and TC02 are the same transaction type for two different merchants.
        self.check("TC01 - merchant with permission is approved", "0210", "00",
                   "0200", "4F0000", "MERCHANT0000002", True)
        self.check("TC02 - registered merchant without permission is declined locally", "0210", "58",
                   "0200", "4F0000", "MERCHANT0000003", False)
        self.check("TC03 - permitted pre-authorization is forwarded", "0110", "00",
                   "0100", "600000", "MERCHANT0000004", True)
        self.check("TC04 - merchant's permitted purchase is approved", "0210", "00",
                   "0200", "000000", "MERCHANT0000003", True)
        self.check("TC05 - permitted refund is approved", "0210", "00",
                   "0200", "200000", "MERCHANT0000001", True)
        self.check("TC06 - advice retains existing forwarding behavior", "0230", "00",
                   "0220", "000000", "MERCHANT0000003", True)
        self.check("TC07 - reversal retains existing forwarding behavior", "0430", "00",
                   "0420", "000000", "MERCHANT0000003", True)
        self.check("TC08 - network management retains existing forwarding behavior", "0810", "00",
                   "0800", None, None, True)

        # Permission changes are performed while the same gateway process remains running.
        with sqlite3.connect(str(self.test_db)) as db:
            db.execute(
                "INSERT INTO merchant_permissions (merchant_ref, transaction_type) VALUES (?, ?)",
                ("MERCHANT0000003", "020020"),
            )
            db.commit()
        self.check("TC09 - newly inserted permission takes effect without gateway restart", "0210", "00",
                   "0200", "200000", "MERCHANT0000003", True)

        with sqlite3.connect(str(self.test_db)) as db:
            db.execute(
                "DELETE FROM merchant_permissions WHERE merchant_ref=? AND transaction_type=?",
                ("MERCHANT0000003", "020020"),
            )
            db.commit()
        self.check("TC10 - deleted permission takes effect without gateway restart", "0210", "58",
                   "0200", "200000", "MERCHANT0000003", False)

    def stop_services(self) -> None:
        if self.gateway_process:
            self.gateway_process.terminate()
            try:
                self.gateway_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.gateway_process.kill()
                self.gateway_process.wait(timeout=5)
        if self.gateway_log_handle:
            self.gateway_log_handle.close()
        if self.authorizer_thread.is_alive():
            self.authorizer.shutdown()
        self.authorizer.server_close()

    def run(self) -> int:
        try:
            self.create_database_copy()
            self.start_services()
            self.run_cases()
        finally:
            self.stop_services()

        print("\nMerchant Transaction Permissions - Integration Test Results")
        print("=" * 68)
        for result in self.results:
            print(f"{'PASS' if result.passed else 'FAIL'}  {result.name}")
            print(f"      {result.detail}")
        passed = sum(result.passed for result in self.results)
        failed = len(self.results) - passed
        print("-" * 68)
        print(f"Total: {len(self.results)} | PASS: {passed} | FAIL: {failed}")
        print(f"Gateway log: {self.gateway_log}")
        print(f"Temporary database: {self.test_db}")
        print("Original database was not modified.")
        return 0 if failed == 0 and len(self.results) == 10 else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default="./build/gateway",
                        help="path to the compiled gateway executable (default: ./build/gateway)")
    parser.add_argument("--db", default="./payments.sqlite",
                        help="source SQLite database (default: ./payments.sqlite)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        tests = MerchantPermissionsTests(args)
        return tests.run()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        print("Check the gateway path, database path, schema, and build status.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
