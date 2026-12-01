"""PyInstaller entrypoint for VK_WMap."""

from __future__ import annotations

from vkwmap.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
