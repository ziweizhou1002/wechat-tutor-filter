Dim fso, WshShell, scriptDir, envPath, pythonwPath
Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
envPath = fso.BuildPath(scriptDir, ".env")
pythonwPath = ReadEnvValue(fso, envPath, "PYTHONW_PATH")
If pythonwPath = "" Then pythonwPath = "pythonw.exe"

WshShell.CurrentDirectory = scriptDir
WshShell.Run """" & pythonwPath & """ """ & fso.BuildPath(scriptDir, "filter_tutor.py") & """ --daemon", 0, False

Function ReadEnvValue(fsoObj, filePath, targetKey)
    ReadEnvValue = ""
    If Not fsoObj.FileExists(filePath) Then Exit Function
    Dim stream, line, eqPos, k, v
    Set stream = fsoObj.OpenTextFile(filePath, 1, False, -2)
    Do Until stream.AtEndOfStream
        line = Trim(stream.ReadLine)
        If line <> "" And Left(line, 1) <> "#" Then
            eqPos = InStr(line, "=")
            If eqPos > 1 Then
                k = Trim(Left(line, eqPos - 1))
                If k = targetKey Then
                    v = Trim(Mid(line, eqPos + 1))
                    If Len(v) >= 2 And ((Left(v, 1) = """" And Right(v, 1) = """") Or (Left(v, 1) = "'" And Right(v, 1) = "'")) Then
                        v = Mid(v, 2, Len(v) - 2)
                    End If
                    ReadEnvValue = v
                    Exit Do
                End If
            End If
        End If
    Loop
    stream.Close
End Function
