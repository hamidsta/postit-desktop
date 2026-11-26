@echo off
rem Lance le Post-it sans fenetre de console.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw "%~dp0postit.py" & exit /b)
where pyw >nul 2>nul && (start "" pyw "%~dp0postit.py" & exit /b)
echo Python 3 est introuvable. Installez-le depuis https://www.python.org/downloads/
pause
