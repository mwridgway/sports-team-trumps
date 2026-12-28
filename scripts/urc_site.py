"""Requests to unitedrugby.com. The site limits how fast it is asked (HTTP 429), so slow down when it says so."""
import email.utils
import json
import math
import time
import urllib.error
import urllib.request
from datetime import timezone

API = "https://www.unitedrugby.com/graphql"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
MAX_WAIT = 120


def wait_after(error, attempt=0):
    """Seconds to wait before asking again, or None when we must not: a 403, or a wait too long for one run."""
    if not isinstance(error, urllib.error.HTTPError):
        return 2 ** attempt
    if error.code == 403:
        return None
    asked = (error.headers.get("Retry-After") or "").strip()
    if asked.isdigit():
        wait = int(asked)
    elif asked:
        until = email.utils.parsedate_to_datetime(asked)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        wait = max(0, math.ceil(until.timestamp() - time.time()))
    else:
        wait = 30 * (attempt + 1) if error.code == 429 else 2 ** attempt
    return wait if wait <= MAX_WAIT else None


def gql(query, variables=None, retries=4):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json", "User-Agent": UA})
    for attempt in range(retries):
        try:
            resp = json.load(urllib.request.urlopen(req, timeout=90))
            if resp.get("errors"):
                raise RuntimeError(resp["errors"])
            return resp["data"]
        except (OSError, json.JSONDecodeError) as e:
            wait = wait_after(e, attempt)
            if attempt == retries - 1 or wait is None:
                raise
            time.sleep(wait)
