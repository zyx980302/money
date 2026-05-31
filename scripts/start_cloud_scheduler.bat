@echo off
setlocal

cd /d %~dp0..

if not exist venv\Scripts\python.exe (
  echo Python virtual environment not found at venv\Scripts\python.exe
  echo Create it first with: python -m venv venv
  pause
  exit /b 1
)

venv\Scripts\python.exe scripts\run_scheduler_service.py
