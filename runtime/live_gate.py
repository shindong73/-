"""Fail closed when the authenticated channel is not confirmed live."""
import hashlib
import json
import os
from urllib.request import Request, urlopen

URL = "https://shindong-news-minute-trigger.kkireutv.workers.dev/live-status"

def is_live():
    secret = os.getenv("LIVE_GATE_SECRET", "")
    if len(secret) < 32:
        return False
    try:
        request = Request(URL, headers={"Authorization":"Bearer "+hashlib.sha256(
            secret.encode("utf-8")).hexdigest(),"Cache-Control":"no-store"})
        with urlopen(request,timeout=12) as response:
            return json.load(response).get("live") is True
    except Exception:
        return False

if __name__ == "__main__":
    raise SystemExit(0 if is_live() else 1)
