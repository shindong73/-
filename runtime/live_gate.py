"""Fail closed when the authenticated channel is not confirmed live."""
import hashlib
import json
import os
import sys
from urllib.request import Request, urlopen

URL = "https://shindong-news-minute-trigger.kkireutv.workers.dev/live-status"

def broadcast_status():
    secret = os.getenv("LIVE_GATE_SECRET", "")
    if len(secret) < 32:
        return None
    try:
        request = Request(URL, headers={"Authorization":"Bearer "+hashlib.sha256(
            secret.encode("utf-8")).hexdigest(),"Cache-Control":"no-store"})
        with urlopen(request,timeout=12) as response:
            live = json.load(response).get("live")
            return live if isinstance(live, bool) else None
    except Exception:
        return None


def is_live():
    return broadcast_status() is True

if __name__ == "__main__":
    live = broadcast_status()
    if sys.argv[1:] == ["--probe"]:
        if live is None:
            print("::warning::Worker live status could not be authenticated or verified.")
        else:
            print(f"Authenticated Worker and YouTube OAuth confirmed: {'live' if live else 'offline'}.")
    else:
        raise SystemExit(0 if live is True else 1)
