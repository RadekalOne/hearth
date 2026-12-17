' Wait for the real runner so Task Scheduler receives its exit status.
Set shell = CreateObject("WScript.Shell")
scriptPath = shell.ExpandEnvironmentStrings("%USERPROFILE%\AI Projects\hearth-reflection.ps1")
exitCode = shell.Run("powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & scriptPath & """", 0, True)
WScript.Quit exitCode
