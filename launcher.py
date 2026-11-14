"""Open the local terminal; retain explicit legacy/service launch switches."""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main() -> int:
    args = _parse_args()
    if not (args.api_only or args.dashboard_only or args.legacy_streamlit):
        from scripts.open_app import main as open_terminal
        open_terminal()
        return 0
    processes: list[subprocess.Popen] = []

    try:
        if not args.dashboard_only:
            processes.append(
                _start(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "api.app:app",
                        "--host",
                        args.host,
                        "--port",
                        str(args.api_port),
                    ]
                )
            )
            print(f"API:       http://{args.host}:{args.api_port}", flush=True)
            print(f"API docs:  http://{args.host}:{args.api_port}/docs", flush=True)

        if not args.api_only:
            processes.append(
                _start(
                    [
                        sys.executable,
                        "-m",
                        "streamlit",
                        "run",
                        "dashboard/app.py",
                        "--server.address",
                        args.host,
                        "--server.port",
                        str(args.dashboard_port),
                    ]
                )
            )
            print(f"Dashboard: http://{args.host}:{args.dashboard_port}", flush=True)

        print("Pulsa Ctrl+C para parar los servicios.", flush=True)
        while processes:
            for process in list(processes):
                code = process.poll()
                if code is not None:
                    processes.remove(process)
                    if code != 0:
                        print(f"Un servicio termino con codigo {code}.", flush=True)
            time.sleep(1)
        return 0
    except KeyboardInterrupt:
        print("\nParando servicios...", flush=True)
        _stop_all(processes)
        return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Launch Finding Alphas services.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8000)
    parser.add_argument("--dashboard-port", type=int, default=8501)
    parser.add_argument("--api-only", action="store_true")
    parser.add_argument("--dashboard-only", action="store_true")
    parser.add_argument("--legacy-streamlit",action="store_true",help="Abrir interfaz Streamlit anterior y API para compatibilidad")
    args = parser.parse_args()
    if args.api_only and args.dashboard_only:
        parser.error("--api-only and --dashboard-only cannot be combined")
    return args


def _start(command: list[str]) -> subprocess.Popen:
    return subprocess.Popen(command, cwd=ROOT)


def _stop_all(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            try:
                process.send_signal(signal.SIGTERM)
            except Exception:
                process.terminate()
    deadline = time.time() + 10
    for process in processes:
        while process.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if process.poll() is None:
            process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
