Option Explicit
Dim shell, fs, root, python, script
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
python = fs.BuildPath(root, ".venv\Scripts\pythonw.exe")
script = fs.BuildPath(root, "scripts\open_app.py")
If Not fs.FileExists(python) Then
  MsgBox "No se encuentra el entorno .venv del proyecto.", 16, "Finding Alphas"
  WScript.Quit 1
End If
shell.CurrentDirectory = root
shell.Run Chr(34) & python & Chr(34) & " " & Chr(34) & script & Chr(34), 0, False
