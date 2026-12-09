# W11D3 — Payment gateway starter project

This is the existing gateway baseline for the capstone. See the student worksheet for the new requirement. All acceptance tests are instructor-only; write your own automated unit tests.

## Build (Linux / WSL)

Requires C++17, CMake, Boost headers, SQLite development headers and Python 3.

```sh
cmake -S . -B build -DBUILD_TESTING=OFF
cmake --build build -j2
python3 tools/init_database.py --db gateway.sqlite
ISO8583_DB_PATH="$PWD/gateway.sqlite" ./build/gateway 127.0.0.1:8500 127.0.0.1:8501
```

Start the existing classroom authorizer on the configured upstream address before sending traffic. The gateway uses the existing two-byte length-prefixed ISO 8583 interface. The original CMake file is preserved; its original test target references instructor-only tests, so disable it for the initial build. Add your own test target as appropriate.

Submit the completed worksheet with the repository clone URL. Keep the implementation and runnable unit tests in your repository. Do not change the database schema for Day 3.
