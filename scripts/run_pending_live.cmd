@echo off
rem Daily free-tier live runs (Windows Task Scheduler). Resumable; stops cleanly at the daily quota.
cd /d "%~dp0.."
python scripts\run_pending_live.py >> evals\results\live\scheduler.log 2>&1
