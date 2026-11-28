"""Local development launcher: `python run_dev.py [--port 8000]`.

Sets development defaults (SQLite file next to this script, a local
hidden-evaluation key, 4 experiment workers) unless already set in the
environment, then starts uvicorn. Production uses Docker Compose instead.
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    os.environ.setdefault("AEGIS_DATABASE_URL", "sqlite:///" + os.path.join(HERE, "aegis-dev.db").replace("\\", "/"))
    os.environ.setdefault("AEGIS_EVAL_KEY", "local-dev-hidden-eval-key-change-me")
    os.environ.setdefault("AEGIS_EXPERIMENT_WORKERS", "4")
    import uvicorn
    uvicorn.run("aegis.main:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
