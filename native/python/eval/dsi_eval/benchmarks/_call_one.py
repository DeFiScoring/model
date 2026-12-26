"""Calls one importable function with the bytes of stdin and writes what it returns.

Usage: python -m dsi_eval.benchmarks._call_one MODULE FUNCTION
"""

import importlib
import sys


def main() -> None:
    result = getattr(importlib.import_module(sys.argv[1]), sys.argv[2])(sys.stdin.buffer.read())
    if result is not None:
        sys.stdout.buffer.write(result if isinstance(result, bytes) else str(result).encode())


if __name__ == "__main__":
    main()
