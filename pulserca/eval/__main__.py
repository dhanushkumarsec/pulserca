"""Module entrypoint: python -m pulserca.eval"""

from __future__ import annotations

import sys

from eval.run_eval import main

if __name__ == "__main__":
    sys.exit(main())
