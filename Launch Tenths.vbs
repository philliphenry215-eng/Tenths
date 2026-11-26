Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

repoRoot = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = repoRoot

pythonwPath = fso.BuildPath(repoRoot, "backend\.venv\Scripts\pythonw.exe")
desktopScript = fso.BuildPath(repoRoot, "backend\desktop_app.py")

If Not fso.FileExists(pythonwPath) Then
    MsgBox "Tenths backend virtual environment not found at:" & vbCrLf & pythonwPath, vbCritical, "Tenths"
    WScript.Quit 1
End If

If Not fso.FileExists(desktopScript) Then
    MsgBox "Tenths desktop launcher not found at:" & vbCrLf & desktopScript, vbCritical, "Tenths"
    WScript.Quit 1
End If

cmd = Chr(34) & pythonwPath & Chr(34) & " " & Chr(34) & desktopScript & Chr(34)
shell.Run cmd, 0, False
