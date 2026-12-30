"""Test package marker for kobra-screen; ensures kobra-screen root and tests dir are importable."""

import os
import sys

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
for _path in (_TESTS_DIR, _ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# The screen flushes the printer's flash after every settings write. On a PC that waits for all other programs' data too
# and makes the tests many times slower; what is written does not change.
os.sync = lambda: None
