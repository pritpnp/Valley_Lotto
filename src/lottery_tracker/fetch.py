"""Download PA's scratch-off data.

PA's site turns away non-browser user agents (you'll get a 403 otherwise), so we
send a normal desktop browser UA. Network access is required at runtime — the
site is *not* reachable from every sandbox, so failures are reported clearly.

Since PA's new site of Dec 14 2026 the lists come from its own data, the same
the site's pages are drawn from: JSON at ``/api/v1/scratch-offs``. The "print"
pages this used to read (``Print-Scratch-Offs.aspx``) answer 404 now.
"""

from __future__ import annotations

import json
import time

import requests

API = "https://www.palottery.pa.gov/api/v1/scratch-offs"
# Authoritative list of games still on sale right now. We treat "active = appears
# here" and infer an ending the moment a game we carry drops off this list.
ACTIVE_URL = API + "/games"
# Prize counts: the top six prize tiers of every game with prizes left (ended
# games too, while their winners can still be claimed).
REMAINING_URL = API + "/games/prizes-remaining"
SALES_ENDED_URL = API + "/games/sales-ended"
# One game in full: its odds and its PA Bulletin notice (the printed prizes).
GAME_URL = API + "/games/{number}"
PAGE_SIZE = 50          # the most PA gives in one page
MAX_PAGES = 100         # far past any list PA has (sales ended: 9 pages in Dec 2026)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class FetchError(RuntimeError):
    """PA's site didn't answer: down, slow or busy. The next run tries again."""


class GoneError(RuntimeError):
    """The address isn't there any more (404/410): PA moved it, as with its new
    site. That's no outage, so it isn't retried or forgiven: the run fails and
    says so, rather than warning quietly at every run."""


class DataError(RuntimeError):
    """PA answered, but not with the list of games it serves: the shape changed."""


# PA's print pages are generated on demand and can take a while under load —
# a scheduled run has seen the server accept the connection and then simply not
# answer. Waiting longer, and waiting longer between tries, costs nothing on a
# twice-a-day job and turns most of those into a success.
_BACKOFF = (3, 8, 20, 45)      # seconds between attempts


def fetch(url: str, *, retries: int = 5, timeout: int = 60) -> str:
    """GET ``url`` and return the HTML text, retrying transient failures."""
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=timeout)
            if resp.status_code in (404, 410):
                raise GoneError(f"{url} answered {resp.status_code}: PA has moved or "
                                f"removed it.")
            resp.raise_for_status()
            if not resp.text.strip():
                raise FetchError(f"Empty response body from {url}")
            return resp.text
        except GoneError:
            raise
        except Exception as e:  # noqa: BLE001 — we re-raise a wrapped error below
            last_err = e
            if attempt < retries - 1:
                wait = _BACKOFF[min(attempt, len(_BACKOFF) - 1)]
                print(f"  {url.rsplit('/', 1)[-1]}: {type(e).__name__}, "
                      f"retrying in {wait}s ({attempt + 1}/{retries})", flush=True)
                time.sleep(wait)
    raise FetchError(f"Failed to fetch {url} after {retries} attempts: {last_err}")


def fetch_list(url: str, **kw) -> str:
    """Every game on one of PA's lists, as one JSON array (text). PA serves them
    ``PAGE_SIZE`` at a time, with the list's total on every page."""
    items: list = []
    for page in range(1, MAX_PAGES + 1):
        text = fetch(f"{url}?page={page}&pageSize={PAGE_SIZE}", **kw)
        try:
            data = json.loads(text)
            batch, total = data["items"], int(data["totalItems"])
        except (ValueError, KeyError, TypeError) as e:
            raise DataError(f"{url} didn't answer with PA's list of games; it starts "
                            f"{text.strip()[:40]!r}.") from e
        if not isinstance(batch, list):
            raise DataError(f"{url} changed shape: its \"items\" isn't a list.")
        items += batch
        if not batch or len(items) >= total:
            break
    return json.dumps(items)


def fetch_sales_ended(**kw) -> str:
    return fetch_list(SALES_ENDED_URL, **kw)


def fetch_remaining(**kw) -> str:
    return fetch_list(REMAINING_URL, **kw)


def fetch_active(**kw) -> str:
    return fetch_list(ACTIVE_URL, **kw)


def fetch_game(number: str, **kw) -> str:
    return fetch(GAME_URL.format(number=number), **kw)
