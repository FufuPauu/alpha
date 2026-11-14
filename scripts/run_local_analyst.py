"""Run the portable research LLM on loopback; terminate with Ctrl+C."""
from pathlib import Path
import json
import subprocess


def command():
    cfg = json.loads((Path(__file__).resolve().parents[1]/".local_models"/"analyst.json").read_text(encoding="utf-8"))
    return [cfg["executable"], "-m", cfg["model_path"], "--host", cfg["host"], "--port", str(cfg["port"]),
            "-c", "8192", "-t", "6", "--parallel", "1"]


if __name__ == "__main__":
    process = subprocess.Popen(command(), creationflags=0x08000000)
    try:
        process.wait()
    except KeyboardInterrupt:
        process.terminate()
        process.wait(timeout=15)
