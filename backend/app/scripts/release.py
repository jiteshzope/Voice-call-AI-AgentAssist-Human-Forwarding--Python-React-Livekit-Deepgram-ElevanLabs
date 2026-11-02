"""Release step for deployments: run migrations, optionally seed demo data.

    python -m app.scripts.release          # alembic upgrade head
    SEED_DEMO_DATA=true python -m app.scripts.release   # + demo accounts and slots (idempotent)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]


def main() -> int:
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND_DIR, check=True)
    if os.environ.get("SEED_DEMO_DATA", "").lower() in ("1", "true", "yes"):
        subprocess.run([sys.executable, "-m", "app.scripts.seed", "--with-slots"], cwd=BACKEND_DIR, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
