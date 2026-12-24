#!/bin/sh
cd "$(dirname "$0")"
if command -v python3 >/dev/null 2>&1; then python3 run.py; else echo "Python 3.9+ is required: https://www.python.org/downloads/"; fi
printf "Press Enter to close"; read _
