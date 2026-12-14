@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $sc = $ws.CreateShortcut([IO.Path]::Combine($ws.SpecialFolders('Desktop'), 'ScopeIQ.lnk')); $sc.TargetPath = [IO.Path]::Combine('%CD%', 'Launch ScopeIQ.bat'); $sc.WorkingDirectory = '%CD%'; $sc.Description = 'ScopeIQ - Automated Business Analysis & Solution Planning (offline)'; $ico = [IO.Path]::Combine('%CD%', 'scopeiq.ico'); if (Test-Path $ico) { $sc.IconLocation = $ico }; $sc.Save()"
echo.
echo Desktop shortcut created: ScopeIQ
echo.
pause
