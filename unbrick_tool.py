#!/usr/bin/env python3
"""Zgodnosc wsteczna: `python unbrick_tool.py ...` == `python -m huawei_mut ...` (kod w pakiecie huawei_mut/)."""
import sys

from huawei_mut.cli import main

if __name__ == "__main__":
    sys.exit(main())
