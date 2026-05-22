#!/usr/bin/env python3
"""
Create a Windows Task Scheduler task to run the session archiver every 3 days.
Run once: python tools/setup_session_archiver_task.py
Requires: Windows, Python on PATH (or adjust PYTHON_PATH below).
"""
import subprocess
import sys
import os
import json

TASK_NAME = "ClaudeSessionArchiver"


def load_config():
    vault_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config_path = os.path.join(vault_root, 'archiver_config.json')
    with open(config_path, 'r') as f:
        return json.load(f), vault_root


def task_exists():
    result = subprocess.run(
        ['schtasks', '/Query', '/TN', TASK_NAME],
        capture_output=True, text=True
    )
    return result.returncode == 0


def delete_task():
    subprocess.run(
        ['schtasks', '/Delete', '/TN', TASK_NAME, '/F'],
        check=True, capture_output=True
    )
    print(f"[setup] Deleted existing task: {TASK_NAME}")


def create_task(vault_root: str, schedule_time: str):
    python_exe = sys.executable
    script_path = os.path.join(vault_root, 'tools', 'session_archiver.py')

    # schtasks /Create with DAILY trigger, then modify to run every 3 days
    # We use /RI (repeat interval) with /SC DAILY /MO 3 for every 3 days
    cmd = [
        'schtasks', '/Create',
        '/TN', TASK_NAME,
        '/TR', f'"{python_exe}" "{script_path}"',
        '/SC', 'DAILY',
        '/MO', '3',
        '/ST', schedule_time,
        '/IT',   # run only when user logged on (so Claude process is detectable)
        '/F',    # force overwrite if exists
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"[setup] ERROR creating task: {result.stderr}")
        raise RuntimeError(f"schtasks failed: {result.stderr}")
    print(f"[setup] Task created: {TASK_NAME}")
    print(f"[setup] Runs every 3 days at {schedule_time}")
    print(f"[setup] Action: {python_exe} {script_path}")


def verify_task():
    result = subprocess.run(
        ['schtasks', '/Query', '/TN', TASK_NAME, '/FO', 'LIST'],
        capture_output=True, text=True
    )
    print("\n[setup] Task details:")
    print(result.stdout)


def main():
    config, vault_root = load_config()
    schedule_time = config.get('schedule_time', '02:00')

    if task_exists():
        print(f"[setup] Task '{TASK_NAME}' already exists. Recreating...")
        delete_task()

    create_task(vault_root, schedule_time)
    verify_task()
    print("[setup] Done. Task will next run according to schedule.")
    print("[setup] To trigger immediately for testing:")
    print(f"  schtasks /Run /TN {TASK_NAME}")


if __name__ == '__main__':
    main()
