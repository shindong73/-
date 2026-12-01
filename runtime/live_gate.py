"""Fail closed when the authenticated channel is not confirmed live."""
import hashlib
import json
import os
import sys
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

URL = "https://shindong-news-minute-trigger.kkireutv.workers.dev/live-status"

def broadcast_status(*, report=False):
    secret = os.getenv("LIVE_GATE_SECRET", "")
    if len(secret) < 32:
        if report:
            print("::warning::Worker status check has no configured authentication secret.")
        return None
    try:
        request = Request(URL, headers={"Authorization":"Bearer "+hashlib.sha256(
            secret.encode("utf-8")).hexdigest(),"Cache-Control":"no-store",
            "User-Agent":"PRISM-NEWS-LIVE-GATE/1.0","Accept":"application/json"})
        with urlopen(request,timeout=12) as response:
            live = json.load(response).get("live")
            return live if isinstance(live, bool) else None
    except HTTPError as error:
        if report:
            print(f"::warning::Worker live status returned HTTP {error.code}.")
    except URLError:
        if report:
            print("::warning::Worker live status could not be reached from this runner.")
    except (ValueError, AttributeError, OSError):
        if report:
            print("::warning::Worker live status did not return a usable result.")
    return None


def is_live():
    return broadcast_status() is True

if __name__ == "__main__":
    probe = sys.argv[1:] == ["--probe"]
    live = broadcast_status(report=probe)
    if probe:
        if live is None:
            print("::warning::Worker live status could not be authenticated or verified.")
        else:
            print(f"Authenticated Worker and YouTube OAuth confirmed: {'live' if live else 'offline'}.")
    else:
        raise SystemExit(0 if live is True else 1)
