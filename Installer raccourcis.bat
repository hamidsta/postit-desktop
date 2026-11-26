@echo off
echo Post-it : raccourcis
echo.
echo   1 = Creer un raccourci sur le Bureau
echo   2 = Lancer le Post-it au demarrage de Windows
echo   3 = Ne plus le lancer au demarrage
echo.
choice /c 123 /n /m "Votre choix (1, 2 ou 3) : "
set MODE=Bureau
if errorlevel 2 set MODE=DemarrageOn
if errorlevel 3 set MODE=DemarrageOff
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0raccourcis.ps1" -Mode %MODE%
echo.
pause
