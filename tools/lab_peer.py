#!/usr/bin/env python3
"""Manual local ISO 8583 traffic generator and synthetic authorizer, not a test suite."""
import argparse
from datetime import datetime, timezone
import secrets
import socket
import socketserver

WIDTH = {2:19, 3:6, 4:12, 11:6, 13:4, 37:12, 39:2, 42:15, 49:3}


def encode(mti, fields):
    bitmap = sum(1 << (64-de) for de in fields)
    payload = mti + f'{bitmap:016X}'
    for de, val in sorted(fields.items()):
        if de == 2:
            if len(val) > WIDTH[de]:
                raise ValueError('DE2 too long')
            payload += f'{len(val):02d}'
        elif len(val) != WIDTH[de]:
            raise ValueError(f'DE{de} must have {WIDTH[de]} characters')
        payload += val
    return payload.encode('ascii')


def decode(payload):
    text = payload.decode('ascii')
    bitmap = int(text[4:20], 16)
    pos, fields = 20, {}
    for de in range(1, 65):
        if bitmap & (1 << (64-de)):
            if de not in WIDTH:
                raise ValueError(f'Unsupported lab field DE{de}')
            if de == 2:
                width = int(text[pos:pos+2]); pos += 2
            else:
                width = WIDTH[de]
            fields[de] = text[pos:pos+width]
            if len(fields[de]) != width:
                raise ValueError('Truncated field')
            pos += width
    if pos != len(text):
        raise ValueError('Trailing payload bytes')
    return text[:4], fields


def read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size-len(data))
        if not chunk:
            raise EOFError('Connection closed')
        data.extend(chunk)
    return bytes(data)


def receive(sock):
    return read_exact(sock, int.from_bytes(read_exact(sock, 2), 'big'))


def send(sock, payload):
    sock.sendall(len(payload).to_bytes(2, 'big') + payload)


class Peer(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(300)
        while True:
            try:
                mti, fields = decode(receive(self.request))
                response = mti[:2] + str(int(mti[2])+1) + mti[3:]
                reply = {de:fields[de] for de in (11,13,37) if de in fields}
                reply[39] = self.server.response_code
                print(f'Authorizer RX MTI={mti} DE3={fields.get(3, "-")} '
                      f'DE42={fields.get(42, "-")} STAN={fields.get(11, "-")} '
                      f'RRN={fields.get(37, "-")}', flush=True)
                send(self.request, encode(response, reply))
            except (EOFError, OSError, ValueError):
                return


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    server = sub.add_parser('authorizer')
    server.add_argument('--port', type=int, default=8501)
    server.add_argument('--code', default='00')
    client = sub.add_parser('client')
    client.add_argument('--port', type=int, default=8500)
    client.add_argument('--mti', choices=['0100','0200','0220','0420','0800'], default='0200')
    client.add_argument('--de3', default='000000')
    client.add_argument('--merchant', default='MERCHANT0000001')
    client.add_argument('--amount', type=int, default=500)
    client.add_argument('--stan')
    client.add_argument('--rrn')
    args = parser.parse_args()
    if args.mode == 'authorizer':
        if len(args.code)!=2 or not args.code.isascii():
            parser.error('Response code must have two ASCII characters')
        with Server(('127.0.0.1', args.port), Peer) as service:
            service.response_code = args.code
            print(f'Synthetic authorizer listening on 127.0.0.1:{args.port}', flush=True)
            service.serve_forever()
        return
    f = {11:args.stan or f'{secrets.randbelow(1000000):06d}',
         13:datetime.now(timezone.utc).strftime('%m%d'),
         37:args.rrn or f'{secrets.randbelow(10**12):012d}'}
    if args.mti != '0800':
        if not 0 <= args.amount < 10**12:
            parser.error('Amount must be a nonnegative 12-digit minor-unit value')
        f.update({2:'4111111111111111',3:args.de3,4:f'{args.amount:012d}',42:args.merchant,49:'566'})
    request = encode(args.mti, f)
    print(f'Client TX MTI={args.mti} STAN={f[11]} RRN={f[37]} '
          f'DE3={f.get(3,"-")} DE42={f.get(42,"-")}')
    with socket.create_connection(('127.0.0.1',args.port), timeout=5) as sock:
        send(sock, request)
        mti, reply = decode(receive(sock))
        print(f'Client RX MTI={mti} DE39={reply.get(39,"-")} STAN={reply.get(11,"-")} RRN={reply.get(37,"-")}')


if __name__ == '__main__':
    main()
