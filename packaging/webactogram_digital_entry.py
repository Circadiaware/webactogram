"""Entry point for the standalone timestamp-only digital actogram Windows package."""

import sys

from webactogram.digital.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
