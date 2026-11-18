"""Double-click launcher: start a local dashboard and open its browser page."""
from pathlib import Path
import ctypes
import os
import sys
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from scripts.terminal_runtime import URL,health,ready,ensure_runtime


def main(open_browser=True):
    from scripts.cloud_sync import sync
    try:sync()
    except Exception:
        # Opening the local viewer must not depend on GitHub connectivity.
        pass
    from utils.runtime_identity import build_id
    ensure_runtime(build_id())
    if open_browser:webbrowser.open(URL, new=2)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if os.name=="nt":
            ctypes.windll.user32.MessageBoxW(None,str(exc),"Finding Alphas",0x10)
        else:
            raise
