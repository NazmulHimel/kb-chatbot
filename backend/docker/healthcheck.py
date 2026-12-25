"""Healthy: the API answers and its database is there and migrated."""

import json
import sys
import urllib.request

try:
    with urllib.request.urlopen("http://127.0.0.1:8000/api/v1/health", timeout=4) as response:
        status = json.load(response)["status"]
except Exception as exc:
    sys.exit(f"no answer: {exc}")
sys.exit(None if status == "ok" else f"status: {status}")
