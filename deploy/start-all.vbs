' 一键启动三个服务（放开机启动文件夹，或手动双击附近的 bat）
'   8901 aip-dev-mcp  MCP（开发探测工具：gateway/db/oracle/nacos/redis）
'   8900 qa 平台 MCP  MCP（走查测试登记，给组员的 agent）
'   8899 qa 平台看板  网页
Dim sh, fso, dir
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
sh.Run "cmd /c cd /d """ & dir & """ && call deploy\start-aipdev.bat", 0, False
sh.Run "cmd /c cd /d """ & dir & """ && call deploy\start-qa-mcp.bat", 0, False
sh.Run "cmd /c cd /d """ & dir & """ && call deploy\start-qa-board.bat", 0, False
