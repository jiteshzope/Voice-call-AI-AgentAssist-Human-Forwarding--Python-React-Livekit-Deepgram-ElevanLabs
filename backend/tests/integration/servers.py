"""Start real uvicorn processes for multi-process tests."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[2]
# The production server options that matter for behaviour over a connection (see the Dockerfile).
SERVER_ARGS = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--timeout-keep-alive", "75"]


@contextmanager
def uvicorn_processes(*ports: int, extra_env: dict[str, str] | None = None):
    env = {**os.environ, "PYTHONUNBUFFERED": "1", **(extra_env or {})}
    procs = [
        subprocess.Popen(
            [*SERVER_ARGS, "--port", str(port)],
            cwd=BACKEND_DIR,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for port in ports
    ]
    try:
        deadline = time.time() + 40
        for port in ports:
            while True:
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.time() > deadline:
                    raise RuntimeError(f"uvicorn on port {port} did not become healthy")
                time.sleep(0.3)
        yield [f"http://127.0.0.1:{port}" for port in ports]
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
