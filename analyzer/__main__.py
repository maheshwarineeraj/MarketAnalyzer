"""`python -m analyzer` — the same entry point as the `analyzer` script.

The desktop app spawns the server this way rather than through the console
script, because the console script's location depends on how the package was
installed while `sys.executable -m` is true wherever it runs from.
"""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
