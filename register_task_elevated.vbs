Set oShell = CreateObject("Shell.Application")
oShell.ShellExecute "cmd.exe", "/c """ & Replace(WScript.ScriptFullName, "register_task_elevated.vbs", "setup_task.bat") & """", "", "runas", 1
