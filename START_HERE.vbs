' RAVEN launcher (recommended entry point).
' Launches the bundled pythonw.exe DIRECTLY, which has no console window at all -> the app
' opens with NO cmd window. Only if no python is bundled yet does it run the one-time
' (visible) setup worker. Close the app window (X) to quit.
Option Explicit
Dim fso, sh, base, pyw, venvpyw
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")
base = fso.GetParentFolderName(WScript.ScriptFullName)
pyw     = base & "\python-embed\pythonw.exe"
venvpyw = base & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(pyw) Then
    sh.Run """" & pyw & """ """ & base & "\launcher.py""", 0, False
ElseIf fso.FileExists(venvpyw) Then
    sh.Run """" & venvpyw & """ """ & base & "\launcher.py""", 0, False
Else
    ' no bundled python yet -> run the visible setup worker once (builds env from wheels)
    sh.Run """" & base & "\START_HERE.bat""", 1, False
End If
