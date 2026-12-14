"""Parse the PA Lottery print pages into ``Game`` records.

These pages are server-rendered HTML tables. Because the PA Lottery occasionally
tweaks column wording/order, we DON'T hard-code column positions. Instead we read
the header row and map each header cell to a canonical field using the synonym
lists below (case-insensitive substring match). To adapt to a wording change you
usually only add one synonym here — no other code changes.

If a page can't be mapped to the columns we need, parsing raises ``ParseError``
with the headers it actually saw, so the failure is obvious instead of silent.
"""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .model import Game, _money_to_num


class ParseError(RuntimeError):
    pass


# Canonical field -> list of header substrings that indicate that field.
# Order matters only in that the first canonical field whose synonym matches wins
# for a given header cell.
# Used by the generic table parser for the Active and Sales-Ended pages. The
# Remaining page has its own dedicated parser (multi-value columns) below.
_SYNONYMS: dict[str, list[str]] = {
    "game_number": ["game number", "game no", "game #", "game num", "number"],
    "name": ["game name", "name", "title", "game"],
    "price": ["price", "ticket price", "cost"],
    "on_sale_date": ["on sale", "start", "launch", "first day"],
    "sales_end_date": ["sales end", "end sale", "last day to sell", "sale end", "end date"],
    "claim_deadline": ["claim", "redeem", "last day to claim", "expiration", "expire"],
}

_INT_RE = re.compile(r"-?\d[\d,]*")
_MONEY_RE = re.compile(r"\$?\s*([\d,]+(?:\.\d+)?)")
_GAMENO_RE = re.compile(r"\b(\d{3,5})\b")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _to_int(text: str) -> int | None:
    if text is None:
        return None
    m = _INT_RE.search(text.replace(" ", " "))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _to_price(text: str) -> float | None:
    if not text:
        return None
    m = _MONEY_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _map_header(label: str) -> str | None:
    """Return the canonical field for a header label, or None if unrecognized.

    More-specific synonyms (e.g. "top prizes remaining") are checked before the
    looser ones ("prizes remaining") because the dict is ordered that way and we
    return on the first hit per canonical field, longest-synonym-first.
    """
    low = _clean(label).lower()
    best: tuple[int, str] | None = None  # (synonym length, field)
    for field, syns in _SYNONYMS.items():
        for syn in syns:
            if syn in low:
                if best is None or len(syn) > best[0]:
                    best = (len(syn), field)
    return best[1] if best else None


def _header_cells(table) -> list[str]:
    head = table.find("thead")
    if head:
        row = head.find("tr")
    else:
        row = table.find("tr")
    if not row:
        return []
    return [_clean(c.get_text()) for c in row.find_all(["th", "td"])]


def _data_rows(table):
    body = table.find("tbody") or table
    rows = body.find_all("tr")
    # Drop the header row if there's no <thead>/<tbody> separation.
    if not table.find("thead"):
        rows = rows[1:]
    return rows


def _extract_game_number(cells_text: list[str], row) -> str | None:
    # Prefer a dedicated game-number column value; fall back to a link href or
    # any standalone 3-5 digit token in the row.
    for a in row.find_all("a", href=True):
        m = re.search(r"(?:id|game|number)=(\d{3,5})", a["href"], re.I)
        if m:
            return m.group(1)
    for txt in cells_text:
        m = _GAMENO_RE.fullmatch(_clean(txt))
        if m:
            return m.group(1)
    return None


def parse_table(html: str, *, required: set[str], status: str) -> list[Game]:
    """Parse the first table whose headers cover ``required`` canonical fields."""
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")
    if not tables:
        raise ParseError("No <table> elements found on the page.")

    best_table = None
    best_mapping: dict[int, str] = {}
    best_score = -1
    seen_headers: list[list[str]] = []

    for table in tables:
        headers = _header_cells(table)
        if not headers:
            continue
        seen_headers.append(headers)
        mapping = {}
        for idx, label in enumerate(headers):
            field = _map_header(label)
            if field and field not in mapping.values():
                mapping[idx] = field
        score = len(required & set(mapping.values()))
        if score > best_score:
            best_score, best_table, best_mapping = score, table, mapping

    if best_table is None or not (required <= set(best_mapping.values())):
        raise ParseError(
            f"Could not find a table with required columns {sorted(required)}.\n"
            f"Headers seen on the page: {seen_headers}\n"
            "Add the page's wording to _SYNONYMS in parse.py to fix this."
        )

    games: list[Game] = []
    for row in _data_rows(best_table):
        cells = row.find_all(["td", "th"])
        if not cells:
            continue
        cells_text = [_clean(c.get_text()) for c in cells]
        values: dict[str, str] = {}
        for idx, field in best_mapping.items():
            if idx < len(cells_text):
                values[field] = cells_text[idx]

        game_number = values.get("game_number") or _extract_game_number(cells_text, row)
        if not game_number:
            continue  # skip subtotal / blank rows
        game_number = _clean(game_number)
        # If the number column held extra text, keep just the digits.
        m = _GAMENO_RE.search(game_number)
        if m:
            game_number = m.group(1)

        g = Game(game_number=game_number, status=status, source_pages=[status_to_page(status)])
        g.name = clean_name(values.get("name", ""))
        g.price = _to_price(values.get("price", ""))
        g.on_sale_date = values.get("on_sale_date") or None
        g.sales_end_date = values.get("sales_end_date") or None
        g.claim_deadline = values.get("claim_deadline") or None
        games.append(g)

    return games


def status_to_page(status: str) -> str:
    return "sales_ended" if status == "ended" else "remaining"


# PA decorates game names with a "NEW " prefix and an " Available on iLottery"
# suffix; strip them so names match across pages and read cleanly in reports.
_NAME_PREFIX_RE = re.compile(r"^\s*NEW\s+", re.I)
_NAME_SUFFIX_RE = re.compile(r"\s*Available on iLottery\.?\s*$", re.I)


def clean_name(name: str) -> str:
    name = _clean(name)
    name = _NAME_PREFIX_RE.sub("", name)
    name = _NAME_SUFFIX_RE.sub("", name)
    return name.strip()


def parse_sales_ended(html: str) -> list[Game]:
    # Game number is the only thing we strictly need to identify an ended game.
    return parse_table(html, required={"game_number"}, status="ended")


def parse_active(html: str) -> list[Game]:
    """The ActivePrint page: the authoritative list of games still on sale."""
    return parse_table(html, required={"game_number"}, status="active")


# --------------------------------------------------------------------------- #
# Remaining page — dedicated parser
# --------------------------------------------------------------------------- #
# The "Remaining" page is special: two of its columns hold SIX space-separated
# values each — "Top Six Prizes" (the six highest prize amounts) and
# "Wins Remaining" (how many of each are still unclaimed). tier 1 = the top prize.
_TOP_PRIZES_HDR = ("top six prizes", "top prizes", "prize")
_WINS_HDR = ("wins remaining", "prizes remaining", "remaining")
_MONEY_TOKEN_RE = re.compile(r"\$[\d,]+(?:\.\d+)?")


def _find_col(headers: list[str], needles: tuple[str, ...]) -> int | None:
    low = [h.lower() for h in headers]
    for needle in needles:  # most-specific needle first
        for i, h in enumerate(low):
            if needle in h:
                return i
    return None


# Bump whenever parse_detail or parse_bulletin changes what it reads. Every game
# is then re-read from its saved PA pages on the next run. No network is needed,
# and no game needs fixing by hand.
PARSER_VERSION = 2

_DETAIL_TOP_RE = re.compile(r"offers?\s+([\d,]+)\s+[Tt]op\s+[Pp]rize", re.I)
_DETAIL_ODDS_RE = re.compile(r"chances of winning a prize:\s*1:([\d.]+)", re.I)


def parse_detail(html: str) -> dict:
    """Pull the top-prize count, overall odds, and the PA Bulletin link from a
    game's detail page.

    PA states it in prose, e.g. "...is a $2 game that offers 7 Top Prizes of
    $17,000." and "Overall chances of winning a prize: 1:3.38". The detail page
    also links the official PA Bulletin notice (full prize structure).
    """
    soup = BeautifulSoup(html, "html.parser")
    text = " ".join(soup.get_text(" ").split())
    top = _DETAIL_TOP_RE.search(text)
    odds = _DETAIL_ODDS_RE.search(text)
    bulletin = None
    for a in soup.find_all("a", href=True):
        if "pacodeandbulletin.gov" in a["href"]:
            bulletin = a["href"]
            break
    return {
        "top_prizes_original": int(top.group(1).replace(",", "")) if top else None,
        "odds": f"1:{odds.group(1)}" if odds else None,
        "bulletin_url": bulletin,
    }


def parse_bulletin(html: str) -> dict:
    """Read a PA Bulletin instant-game notice into the printed prize structure.

    The notice's prize table has a headings row naming the "Win:" column (the
    prize) and the "No. Of Winners" column. A prize can be won several ways, so
    the winners are summed per prize value.

    Rules, so any layout PA uses works the same way:

    * The headings row is found by what it says, wherever it sits. One game's
      table opens with a "TICKET FRONT / TICKET BACK" row, and assuming row one
      read the wrong columns entirely.
    * The columns are never guessed. No headings row means no table: the result
      says so and the prize-table figures for that game simply aren't used.
    * A prize that isn't a plain dollar amount ("$1M/YEAR/LIFE") takes the cash
      value the notice itself states ("lump-sum payment of $14,500,000"), which
      is also the figure PA's remaining-prizes list uses. That only happens when
      there is exactly one such prize and exactly one stated lump sum. Otherwise
      it is still counted as a prize, with its value left unknown.

    Returns {"tickets_printed", "payout_pct", "prize_originals" {value: count},
    "prize_other" {text: count}, "table_read": bool, "rows_unread": int,
    "odds_computed"}.
    """
    soup = BeautifulSoup(html, "html.parser")
    full_text = " ".join(soup.get_text(" ").split())
    tickets = None
    m = re.search(r"Approximately\s+([\d,]+)\s+tickets", full_text)
    if m:
        tickets = int(m.group(1).replace(",", ""))
    payout = None
    m = re.search(r"payout percentage is\s+([\d.]+)\s*%", full_text, re.I)
    if m:
        payout = float(m.group(1))
    lump_sums = sorted({_money_to_num(x) for x in
                        re.findall(r"lump-sum payment of (\$\d{1,3}(?:,\d{3})*(?:\.\d{2})?)", full_text)}
                       - {None})

    originals: dict[str, int] = {}
    other: dict[str, int] = {}
    table_read = False
    rows_unread = 0
    for table in soup.find_all("table"):
        rows = [[_clean(c.get_text()) for c in r.find_all(["td", "th"])]
                for r in table.find_all("tr")]
        head = next((i for i, r in enumerate(rows)
                     if any(c.lower().rstrip(":").strip() == "win" for c in r)
                     and any("winners" in c.lower() for c in r)), None)
        if head is None:
            continue
        header = rows[head]
        win_idx = next(i for i, c in enumerate(header) if c.lower().rstrip(":").strip() == "win")
        num_idx = next(i for i, c in enumerate(header) if "winners" in c.lower())
        table_read = True
        for cells in rows[head + 1:]:
            if len(cells) != len(header):
                rows_unread += 1
                continue
            cnt = cells[num_idx].replace(",", "")
            if not cnt.isdigit():
                rows_unread += 1
                continue
            val = _money_to_num(cells[win_idx])
            if val is None:
                other[cells[win_idx]] = other.get(cells[win_idx], 0) + int(cnt)
            else:
                originals[str(val)] = originals.get(str(val), 0) + int(cnt)
        break

    if len(other) == 1 and len(lump_sums) == 1:
        (count,) = other.values()
        key = str(lump_sums[0])
        originals[key] = originals.get(key, 0) + count
        other = {}

    # Overall odds of winning ANY prize = tickets / total winners, every prize
    # counted whether or not its dollar value is known.
    odds_computed = None
    total_winners = sum(originals.values()) + sum(other.values())
    if tickets and total_winners:
        odds_computed = f"1:{tickets / total_winners:.2f}"
    return {"tickets_printed": tickets, "payout_pct": payout,
            "prize_originals": originals, "prize_other": other,
            "table_read": table_read, "rows_unread": rows_unread,
            "odds_computed": odds_computed}


def parse_remaining(html: str) -> list[Game]:
    """Parse PA's prizes-remaining table into Games with per-tier prize counts."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    if table is None:
        raise ParseError("No <table> on the Remaining page.")

    headers = _header_cells(table)
    col_num = _find_col(headers, ("game #", "game number", "game no", "number"))
    col_name = _find_col(headers, ("game name", "name"))
    col_price = _find_col(headers, ("price", "cost"))
    col_prizes = _find_col(headers, _TOP_PRIZES_HDR)
    col_wins = _find_col(headers, _WINS_HDR)

    if col_num is None or col_prizes is None or col_wins is None:
        raise ParseError(
            "Remaining page is missing expected columns.\n"
            f"Headers seen: {headers}\n"
            "Update parse_remaining()/_TOP_PRIZES_HDR/_WINS_HDR in parse.py."
        )

    games: list[Game] = []
    for row in _data_rows(table):
        cells = [_clean(c.get_text()) for c in row.find_all(["td", "th"])]
        if not cells or col_num >= len(cells):
            continue
        m = _GAMENO_RE.search(cells[col_num])
        if not m:
            continue
        g = Game(game_number=m.group(1), status="active", source_pages=["remaining"])
        # Capture the detail-page id from the row's link, so we can later look up
        # the original prize counts.
        for a in row.find_all("a", href=True):
            dm = re.search(r"[?&]id=(\d+)", a["href"])
            if dm:
                g.detail_id = dm.group(1)
                break
        if col_name is not None and col_name < len(cells):
            g.name = clean_name(cells[col_name])
        if col_price is not None and col_price < len(cells):
            g.price = _to_price(cells[col_price])

        prize_vals = _MONEY_TOKEN_RE.findall(cells[col_prizes]) if col_prizes < len(cells) else []
        win_counts = [
            int(t.replace(",", ""))
            for t in re.findall(r"\d[\d,]*", cells[col_wins])
        ] if col_wins < len(cells) else []

        tiers = []
        for i, val in enumerate(prize_vals):
            tiers.append({"value": val, "remaining": win_counts[i] if i < len(win_counts) else None})
        g.prize_tiers = tiers
        if tiers:
            g.top_prize_value = tiers[0]["value"]
            g.top_prizes_remaining = tiers[0]["remaining"]
        games.append(g)

    return games


# --------------------------------------------------------------------------- #
# PA's site data (since PA's new site, Dec 14 2026)
# --------------------------------------------------------------------------- #
# PA's new site shows its scratch-offs from its own data (fetch.API): a list of
# games per view, each with its number, name, price, start and end dates and its
# top six prizes with how many of each are left. Read into the same Games the
# print pages gave, in the same formats ("07/2026" on sale, "11/22/2026" end of
# sales, "$5,000" prizes), so the history saved before carries on.
_API_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:T[\d:.]+)?")
_VIEWS = {"active": ("active", "remaining"), "remaining": ("active", "remaining"),
          "ended": ("ended", "sales_ended")}


def _api_date(text) -> tuple[int, int, int] | None:
    m = _API_DATE_RE.fullmatch(text.strip()) if isinstance(text, str) else None
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    return (y, mo, d) if 1 <= mo <= 12 and 1 <= d <= 31 else None


def _api_tiers(prizes) -> list[dict]:
    """PA's top prizes, top first: each prize with its own count left. A prize
    that isn't a dollar amount ("VEHICLE") is kept by its name; PA's empty
    placeholder rows ("0", none left) are dropped."""
    rows = [p for p in prizes if isinstance(p, dict)] if isinstance(prizes, list) else []
    tiers = []
    for p in sorted(rows, key=lambda p: p.get("tier") if isinstance(p.get("tier"), int) else 99):
        desc = _clean(str(p.get("desc") or ""))
        left = p.get("remaining")
        left = left if isinstance(left, int) and not isinstance(left, bool) else (
            _to_int(left) if isinstance(left, str) else None)
        if not desc or (desc == "0" and not left):
            continue
        tiers.append({"value": desc, "remaining": left})
    return tiers


def parse_api_list(text: str, *, view: str) -> list[Game]:
    """One of PA's scratch-off lists (``fetch.fetch_list``) -> Games.

    ``view`` is which list it is: "active" (on sale now), "remaining" (prize
    counts) or "ended" (sales ended). Raises ``ParseError`` when it isn't a list
    of games at all, so a change of shape fails loudly instead of quietly.
    """
    status, page = _VIEWS[view]
    try:
        items = json.loads(text)
    except ValueError as e:
        raise ParseError(f"PA's {view} scratch-offs aren't readable data any more; they "
                         f"start {text.strip()[:40]!r}.") from e
    if not isinstance(items, list):
        raise ParseError(f"PA's {view} scratch-offs changed shape: not a list of games.")
    games: list[Game] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        num = _clean(str(it.get("gameNumber") or ""))
        if not _GAMENO_RE.fullmatch(num):
            continue                              # no game number: nothing to key it by
        g = Game(game_number=num, status=status, source_pages=[page])
        g.name = clean_name(str(it.get("gameName") or ""))
        g.price = _to_price(str(it.get("ticketPrice") or ""))
        start, end = _api_date(it.get("startDate")), _api_date(it.get("endDate"))
        g.on_sale_date = f"{start[1]:02d}/{start[0]}" if start else None
        g.sales_end_date = f"{end[1]:02d}/{end[2]:02d}/{end[0]}" if end else None
        # Prize counts from the prizes-remaining list, and from the sales-ended
        # one for an ended game that isn't on it (PA's print page of prizes
        # remaining listed many more ended games than its new list does). Where
        # a game is on both, the prizes-remaining list wins (merge_games).
        if view in ("remaining", "ended"):
            g.prize_tiers = _api_tiers(it.get("topPrizes"))
            if g.prize_tiers:
                g.top_prize_value = g.prize_tiers[0]["value"]
                g.top_prizes_remaining = g.prize_tiers[0]["remaining"]
        games.append(g)
    return games


def parse_game_api(text: str) -> dict:
    """One game's data (``fetch.fetch_game``): PA's overall odds and its PA
    Bulletin notice, as :func:`parse_detail` read them from the old game page."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    odds = data.get("odds")
    odds = _clean(odds) if isinstance(odds, str) and re.fullmatch(r"\s*1:[\d.]+\s*", odds) else None
    rules = data.get("rulesUrl")
    bulletin = rules if isinstance(rules, str) and "pacodeandbulletin.gov" in rules else None
    return {"top_prizes_original": None, "odds": odds, "bulletin_url": bulletin}


def parse_game_page(text: str) -> dict:
    """A game's own page as saved: PA's data (JSON) since its new site, or the
    old detail page (HTML) before it."""
    return parse_game_api(text) if text.lstrip().startswith("{") else parse_detail(text)
