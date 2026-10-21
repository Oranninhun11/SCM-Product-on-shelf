#!/bin/bash
# macOS: double-click to connect this notebook to AP Checker
cd "$(dirname "$0")" && exec caffeinate -is python3 poc_agent.py  # no idle sleep while measuring
