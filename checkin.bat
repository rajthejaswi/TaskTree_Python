@echo off
if "%~1"=="" (
    echo Error: Comment is required to check in contents.
	echo.
	echo ^> checkin.bat "comments"
    exit /b 1
)
@echo on
git add .
git commit -m *%
git push origin main
