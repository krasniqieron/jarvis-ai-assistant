@echo off
cd /d C:\jarvis
call .venv\Scripts\activate.bat
if /i "%~1"=="" goto ui
if /i "%~1"=="run" goto ui
if /i "%~1"=="coach" goto coach
if /i "%~1"=="mail" goto mail
if /i "%~1"=="today" goto today
if /i "%~1"=="pepper" goto pepper
echo Usage: jarvis [run ^| coach ^| mail ^| today ^| pepper]
goto end
:ui
python ui.py
goto end
:coach
python jarvis.py
goto end
:mail
python mail_agent.py
goto end
:pepper
python pepper.py
goto end
:today
python google_read.py
:end
