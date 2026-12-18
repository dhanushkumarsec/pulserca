"""Wrapper script so `python eval/run_eval.py` works directly."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pulserca.eval.run_eval import main

if __name__ == "__main__":
    sys.exit(main())
