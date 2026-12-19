"""Allow running DysFunc via `python3 -m dysfunc_cli`."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
