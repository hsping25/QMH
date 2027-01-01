"""Install or manage QMH from an extracted release."""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="Install or manage QMH for the current user")
    parser.add_argument("action", nargs="?", default="install",
                        choices=("install", "status", "doctor", "on", "off", "uninstall"))
    parser.add_argument("--workspace", help=argparse.SUPPRESS)  # Accepted for older automation.
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("QMH needs Python 3.11 or newer. See INSTALL.md.")

    sys.path.insert(0, str(ROOT / "src"))
    from qmh.cli import main as qmh

    if args.action != "install":
        return qmh([args.action])
    if qmh(["install-silent"]):
        print("QMH setup did not complete. Run the installer with 'doctor' for details.", file=sys.stderr)
        return 1

    from qmh.config import paused
    from qmh.daemon import available
    from qmh.mcp_server import endpoint_available

    deadline = time.monotonic() + 5
    while not paused() and time.monotonic() < deadline and not (available() and endpoint_available()):
        time.sleep(0.1)
    result = qmh(["doctor"])
    if result == 0:
        print("QMH installed. Use 'qmh status' or run this installer with 'status'.")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
