$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot
if (-not (Test-Path ".venv\Scripts\python.exe")) { py -3 -m venv .venv }
& .venv\Scripts\python.exe -m pip install -r requirements.txt
& .venv\Scripts\python.exe manage.py migrate
& .venv\Scripts\python.exe -m uvicorn django_backend.asgi:application --host 127.0.0.1 --port 8000
