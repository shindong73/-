"""Fail closed when the authenticated channel is not confirmed live."""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

URL = "https://shindong-news-minute-trigger.kkireutv.workers.dev/live-status"

def broadcast_details(*, report=False):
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
            data = json.load(response)
            return data if isinstance(data, dict) and isinstance(data.get("live"), bool) else None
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


def _session_from_details(details, *, report=False):
    if not details or not details["live"]:
        return None
    try:
        identity = details["broadcast_id"]
        value = details["started_at"]
        if not isinstance(identity, str) or not identity or not isinstance(value, str):
            raise ValueError("Missing session identity")
        start = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if (start.tzinfo is None or start.timestamp() <= 0 or
                start.timestamp() > datetime.now(timezone.utc).timestamp() + 300):
            raise ValueError("Invalid broadcast start")
        return identity, start.astimezone(timezone.utc).replace(microsecond=0)
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        if report:
            print("::warning::Worker live broadcast has no verified identity/start time.")
        return None


def broadcast_status(*, report=False):
    details = broadcast_details(report=report)
    if details is None:
        return None
    if not details["live"]:
        return False
    # The health check and AI request gate must not trust an old boolean-only
    # Worker deployment if it can no longer identify the broadcast's start.
    return True if _session_from_details(details, report=report) is not None else None


def broadcast_session(*, report=False):
    """Return the authenticated (broadcast ID, actual UTC start), or fail closed."""
    return _session_from_details(broadcast_details(report=report), report=report)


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
