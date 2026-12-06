"""Start the dashboard over HTTPS (run from the project root: python scripts/run_dashboard.py)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CERT, KEY = ROOT / "certs" / "server.crt", ROOT / "certs" / "server.key"


def main() -> int:
    if not (CERT.exists() and KEY.exists()):
        print("TLS certificate not found. Create a development certificate first:\n"
              "    python scripts/generate_dev_certs.py", file=sys.stderr)
        return 1
    command = [sys.executable, "-m", "streamlit", "run", str(ROOT / "dashboard" / "app.py"),
               "--server.sslCertFile", str(CERT), "--server.sslKeyFile", str(KEY),
               "--server.address", os.getenv("DASHBOARD_HOST", "127.0.0.1")]
    print("Dashboard: https://localhost:8501")
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
