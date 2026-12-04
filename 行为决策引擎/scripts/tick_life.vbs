' tick_life.vbs — 规则引擎定时入口（重建版 2026-11-23）
' 由计划任务「鲸鲸生活-规则引擎」每 10 分钟调用，隐藏窗口运行
Option Explicit
Dim sh, py, script
Set sh = CreateObject("WScript.Shell")
py = "%USERPROFILE%\AppData\Local\Programs\Python\Python314\python.exe"
script = "E:\DSH_work\5.插件\dsh-jingjinglive-鲸鲸生活\规则引擎\src\life_engine.py"
sh.CurrentDirectory = "E:\DSH_tools\launcher"
sh.Run """" & py & """ -X utf8 """ & script & """ --tick", 0, False
