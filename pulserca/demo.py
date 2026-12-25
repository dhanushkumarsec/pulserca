"""CLI entrypoint: python -m pulserca.demo"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from pulserca.config import PROJECT_ROOT


def main() -> int:
    app_path = PROJECT_ROOT / "ui" / "app.py"
    cmd = [sys.executable, "-m", "streamlit", "run", str(app_path), *sys.argv[1:]]
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())
