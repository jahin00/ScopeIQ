@echo off
title Stop ScopeIQ
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8502 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"
echo.
echo ScopeIQ engine stopped. You can close the app window too.
echo.
timeout /t 4 >nul
