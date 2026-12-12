@echo off
if "%~1"=="" (
    echo Error: Comment is required to check in contents.
	echo.
	echo ^> checkin.bat "comments"
    exit /b 1
)
rem The whole comment, with or without quotes around it
set "msg=%*"
set msg=%msg:"=%
@echo on
git add .
git commit -m "%msg%"
git push origin main
