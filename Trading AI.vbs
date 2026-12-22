Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
' stop any old bot instance still using port 5000
sh.Run "cmd /c for /f ""tokens=5"" %a in ('netstat -ano ^| findstr :5000 ^| findstr LISTENING') do taskkill /f /pid %a", 0, True
WScript.Sleep 1000
sh.Run "python -m pip install -q -r requirements.txt", 0, True
sh.Run "pythonw app.py", 0, False
WScript.Sleep 4000
sh.Run "http://127.0.0.1:5000"
