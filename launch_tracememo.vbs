Dim fso, ws, scriptDir, envPath, exePath
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
envPath = fso.BuildPath(scriptDir, ".env")
exePath = ReadEnvValue(fso, envPath, "TRACEMEMO_EXE_PATH")

If exePath = "" Then
    MsgBox "请在 .env 中配置 TRACEMEMO_EXE_PATH 后再运行此脚本。", vbExclamation, "TraceMemo 路径未配置"
    WScript.Quit 1
End If

If Not fso.FileExists(exePath) Then
    MsgBox "找不到 TraceMemo 可执行文件：" & vbCrLf & exePath, vbExclamation, "TraceMemo 文件不存在"
    WScript.Quit 1
End If

ws.CurrentDirectory = fso.GetParentFolderName(exePath)
ws.Run """" & exePath & """", 1, False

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
