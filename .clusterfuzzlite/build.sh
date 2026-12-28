#!/bin/bash -eu
pip3 install --no-cache-dir --require-hashes -r requirements.lock
compile_python_fuzzer fuzz/fuzz_target.py --hidden-import=src
