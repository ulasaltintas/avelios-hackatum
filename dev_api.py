"""Run the API (server.py) and restart it when a .py file in this folder changes.

Used by `npm run dev`. We don't use `uvicorn --reload` because on Windows it restarts by sending Ctrl+C to the
whole console, which also kills the Vite dev server running next to it. This only ever stops its own child.
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent
CMD = [sys.executable, "-m", "uvicorn", "server:app", "--port", "8000"]


def snapshot():
    return {p: p.stat().st_mtime for p in ROOT.glob("*.py")}


def main():
    seen = snapshot()
    proc = subprocess.Popen(CMD, cwd=ROOT)
    try:
        while True:
            time.sleep(0.5)
            now = snapshot()
            if now != seen:
                changed = sorted(p.name for p in now.keys() | seen.keys() if now.get(p) != seen.get(p))
                print(f"[dev_api] {', '.join(changed)} changed, restarting API", flush=True)
                seen = now
                proc.terminate()  # Windows: TerminateProcess on this child only
                proc.wait()
                proc = subprocess.Popen(CMD, cwd=ROOT)
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()
        proc.wait()


if __name__ == "__main__":
    main()
