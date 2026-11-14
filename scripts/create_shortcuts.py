"""Create direct pythonw PLAY shortcuts; no terminal or administrator required."""
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]


def create():
    if sys.platform!="win32":return []
    import win32com.client
    shell=win32com.client.Dispatch("WScript.Shell")
    target=ROOT/".venv"/"Scripts"/"pythonw.exe"
    if not target.exists():raise RuntimeError("Falta .venv/Scripts/pythonw.exe")
    paths=[ROOT/"PLAY Finding Alphas.lnk",Path(shell.SpecialFolders("Desktop"))/"Finding Alphas - PLAY.lnk"]
    for path in paths:
        shortcut=shell.CreateShortcut(str(path))
        shortcut.TargetPath=str(target)
        shortcut.Arguments='"'+str(ROOT/"scripts"/"open_app.py")+'"'
        shortcut.WorkingDirectory=str(ROOT)
        shortcut.Description="PLAY — Abrir la terminal local Finding Alphas sin CMD"
        shortcut.WindowStyle=7
        shortcut.IconLocation=str(target)+",0"
        shortcut.Save()
    return paths


if __name__=="__main__":
    for path in create():print(path)
