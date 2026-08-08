"""`python -m analyzer.desktop` — what the app bundle's launcher runs."""

from __future__ import annotations

import sys

from .menubar import main

if __name__ == "__main__":
    sys.exit(main())
