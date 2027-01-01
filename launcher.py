"""Launch the local research terminal from Windows or the command line."""

from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).resolve().parent/"scripts"/"open_app.py"),run_name="__main__")
