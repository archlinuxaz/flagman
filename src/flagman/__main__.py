"""Allow running flagman with ``python -m flagman``."""

from __future__ import annotations

from flagman.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
