"""Read the draw-game winning numbers: PA's own data, and the old scraper's file.

PA's numbers come from its site's data since its new site of Dec 14 2026 (see
:func:`read_api`). Before that, PA's feed (``game-number-feed.aspx``, kept here
in case it comes back) was one small XML document with the latest
draw of every draw game, in the order PA lists them::

    <game id="12"><title>Powerball</title><drawdate>10/26/2026</drawdate>
      <numbers>18 26 49 50 54 PB: 01 PP: 03</numbers>
      <jackpotdate>10/28/2026</jackpotdate><jackpotamount>$716,000,000</jackpotamount>
      <cashvalue>$307,200,000</cashvalue></game>

The old scraper (``pritpnp/powerball-megamillion``) writes ``lottery.json`` with
just Powerball and Mega Millions. Both are read into the same :class:`Draw`, so
the two can be saved side by side and compared.

Nothing is guessed. A game whose numbers or draw date can't be read exactly is
left out, and the reason is noted in plain words so it can be reported.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from xml.etree.ElementTree import tostring
from xml.parsers import expat

try:  # safer XML parsing when it's installed; the standard library otherwise
    from defusedxml.ElementTree import fromstring  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover — depends on what's installed
    from xml.etree.ElementTree import fromstring

PA_FEED = "pa_feed"
OLD_SCRAPER = "old_scraper"

# The extra balls PA writes after the main numbers, by the label it uses.
EXTRA_NAMES = {
    "WB": "Wild Ball",
    "PB": "Powerball",
    "PP": "Power Play",
    "MB": "Mega Ball",
    "Mill Ball": "Millionaire Ball",
}

# The two games the old scraper covers, as PA's feed numbers them.
POWERBALL, MEGA_MILLIONS = "12", "15"
OLD_GAMES = {
    "powerball": (POWERBALL, "Powerball", "PB"),
    "megaMillions": (MEGA_MILLIONS, "Mega Millions", "MB"),
}


class FeedError(ValueError):
    """The whole document can't be read: nothing from it is used."""


@dataclass
class Draw:
    """One draw of one game, as one source published it."""

    game_id: str
    title: str
    draw_date: str                         # YYYY-MM-DD
    numbers: list[str]                     # as published: "05" stays "05"
    extras: list[dict] = field(default_factory=list)   # [{"code","label","value"}]
    jackpot_date: str | None = None        # the next draw, YYYY-MM-DD
    jackpot_text: str | None = None        # as published
    jackpot_amount: float | None = None    # only when it's plain dollars
    cash_value_text: str | None = None
    cash_value_amount: float | None = None
    raw: str = ""                          # the entry exactly as read
    position: int | None = None            # place in PA's feed (0 = first)
    source: str = PA_FEED

    def extra(self, code: str) -> str | None:
        """The value of one extra ball, e.g. ``extra("PB") == "01"``."""
        for e in self.extras:
            if e.get("code") == code:
                return e.get("value")
        return None


@dataclass
class Reading:
    """What one read of a source gave: the draws, and anything worth a look.

    ``complete`` is False when something (a game, or one of its values) had to
    be left out because it couldn't be read exactly. A new extra-ball label is
    a problem worth reporting, but nothing is left out for it.
    """

    draws: list[Draw]
    problems: list[str] = field(default_factory=list)
    complete: bool = True
    order: list[str] = field(default_factory=list)   # every game id, as listed


# --------------------------------------------------------------------------- #
# Small strict readers shared by both sources
# --------------------------------------------------------------------------- #

NEXT_DRAW_WITHIN = timedelta(days=7)   # every game draws at least once a week


def next_draw_fits(draw_date: str, next_date: str) -> bool:
    """The next draw comes after the draw, and within a week of it (Powerball
    Xs & Os draws weekly). Anything else is a wrong date: the old scraper, for
    one, writes the year that's ending into a January 1 next draw."""
    draw = date.fromisoformat(draw_date)
    return draw < date.fromisoformat(next_date) <= draw + NEXT_DRAW_WITHIN


_MONEY = re.compile(r"\$(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")
_MILLIONS = re.compile(r"\$(\d+(?:\.\d+)?)\s+(million|billion)", re.IGNORECASE)
_SLASH_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


def money_amount(text: str | None) -> float | None:
    """``"$716,000,000"`` -> 716000000.0. Anything else (``"$1,000,000 A Year
    For Life"``, ``"$1,00,000"``, ``"716000000"``) -> None: it isn't a plain amount."""
    m = _MONEY.fullmatch((text or "").strip())
    if not m:
        return None
    return float(Decimal(m.group(1).replace(",", "") + "." + (m.group(2) or "0")))


def millions_amount(text: str | None) -> float | None:
    """The old scraper's ``"$463 Million"`` -> 463000000.0 (Million or Billion
    only; anything else -> None)."""
    m = _MILLIONS.fullmatch((text or "").strip())
    if not m:
        return None
    try:
        scale = 10 ** 6 if m.group(2).lower() == "million" else 10 ** 9
        return float(Decimal(m.group(1)) * scale)
    except InvalidOperation:  # pragma: no cover — the pattern only lets digits through
        return None


def slash_date(text: str | None) -> str | None:
    """``"10/26/2026"`` (month/day/year) -> ``"2026-10-26"``, or None."""
    m = _SLASH_DATE.fullmatch((text or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2))).isoformat()
    except ValueError:            # 02/30/2026
        return None


_MAIN_NUMBER = re.compile(r"\d{1,2}")
# One "LABEL: value" pair; the label may hold spaces ("Mill Ball: 03").
_EXTRA = re.compile(r"\s*([A-Za-z][A-Za-z ]*?)\s*:\s*(\d{1,2})(?=\s|$)")


def split_numbers(text: str) -> tuple[list[str], list[dict], list[str]]:
    """``"18 26 49 50 54 PB: 01 PP: 03"`` -> main numbers, extras, new labels.

    Raises ValueError if the text isn't exactly main numbers followed by
    ``LABEL: value`` pairs. A label we don't know yet is kept (its name is the
    label itself) and returned in the third list so it can be reported.
    """
    text = " ".join((text or "").split())
    main: list[str] = []
    rest = text
    while rest:
        token, _, after = rest.partition(" ")
        if not _MAIN_NUMBER.fullmatch(token):
            break
        main.append(token)
        rest = after
    if not main:
        raise ValueError(f"no winning numbers in “{text}”")
    extras: list[dict] = []
    unknown: list[str] = []
    pos = 0
    while pos < len(rest):
        m = _EXTRA.match(rest, pos)
        if not m:
            raise ValueError(f"can't read “{rest[pos:].strip()}” in “{text}”")
        code, value = m.group(1).strip(), m.group(2)
        if any(e["code"] == code for e in extras):
            raise ValueError(f"“{code}” appears twice in “{text}”")
        if code not in EXTRA_NAMES:
            unknown.append(code)
        extras.append({"code": code, "label": EXTRA_NAMES.get(code, code), "value": value})
        pos = m.end()
    return main, extras, unknown


# --------------------------------------------------------------------------- #
# PA's feed
# --------------------------------------------------------------------------- #

def _text(game, tag: str) -> str | None:
    """An element's text, or None when it's missing or empty (``<jackpotdate />``)."""
    el = game.find(tag)
    if el is None or el.text is None or not el.text.strip():
        return None
    return " ".join(el.text.split())


class _DocumentType(Exception):
    pass


def _declares_a_type(xml_text: str | bytes) -> bool:
    """True if the XML reader itself sees a DOCTYPE or an entity declaration.

    Looking for the text "<!DOCTYPE" isn't enough on its own: in a document
    written in UTF-16 those aren't the bytes, but the reader decodes them and
    would expand the entities. So the document is read once by the same reader
    with nothing but a stop at the first declaration, before anything in it is
    expanded. (Anything it can't read is left to the real reading to report.)"""
    def stop(*_):
        raise _DocumentType
    reader = expat.ParserCreate()
    reader.StartDoctypeDeclHandler = stop
    reader.EntityDeclHandler = stop
    try:
        reader.Parse(xml_text, True)
    except _DocumentType:
        return True
    except Exception:  # noqa: BLE001 — not readable XML: the real reading says so
        pass
    return False


def _raw(el) -> str:
    tail, el.tail = el.tail, None          # just the <game>, not what follows it
    try:
        return tostring(el, encoding="unicode")
    finally:
        el.tail = tail


def read_feed(xml_text: str | bytes) -> Reading:
    """Every game in PA's feed that reads exactly, in the feed's order, plus a
    note for each game left out and each new extra-ball label.

    Raises :class:`FeedError` when the document itself can't be read (not XML,
    not a list of games, or no games at all).
    """
    if isinstance(xml_text, str):
        xml_text = xml_text.lstrip("\ufeff")   # a BOM left in decoded text
    else:
        xml_text = xml_text.lstrip(b"\xef\xbb\xbf")
    # PA's feed has no DOCTYPE. One would be the only way in for entities that
    # expand into huge text or pull in other files, so it's refused before
    # parsing, whichever XML library is installed.
    head = xml_text if isinstance(xml_text, str) else xml_text.decode("utf-8", "replace")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", head, re.IGNORECASE) or _declares_a_type(xml_text):
        raise FeedError("PA's number feed changed shape: it now declares a document type, "
                        "which it never did, so it isn't read.")
    try:
        root = fromstring(xml_text)
    except Exception as e:  # noqa: BLE001 — any parse failure means "not readable"
        raise FeedError(f"PA's number feed isn't readable XML any more ({type(e).__name__}).") from e
    if root.tag != "games":
        raise FeedError(f"PA's number feed changed shape: it starts with <{root.tag}>, not <games>.")
    games = root.findall("game")
    if not games:
        raise FeedError("PA's number feed has no games in it.")

    draws: list[Draw] = []
    problems: list[str] = []
    complete = True
    order: list[str] = []
    for position, el in enumerate(games):
        game_id = (el.get("id") or "").strip()
        if game_id and game_id not in order:
            order.append(game_id)
        title = _text(el, "title")
        name = title or (f"game {game_id}" if game_id else f"entry {position + 1}")
        if not game_id or not title:
            problems.append(f"{name}: it has no {'id' if not game_id else 'name'}; left out.")
            complete = False
            continue
        draw_date = slash_date(_text(el, "drawdate"))
        if draw_date is None:
            problems.append(f"{name}: can't read the draw date “{_text(el, 'drawdate') or ''}”; left out.")
            complete = False
            continue
        try:
            main, extras, unknown = split_numbers(_text(el, "numbers") or "")
        except ValueError as e:
            problems.append(f"{name}: {e}; left out.")
            complete = False
            continue
        for code in unknown:
            # The label is what's new, so it's written outside the quotes: a
            # problem is told apart from the next one with quoted values left out.
            problems.append(f"{name}: a new kind of extra ball, {code}. "
                            f"It's shown as “{code}” until it's given a name.")
        jackpot_date = None
        if _text(el, "jackpotdate") is not None:
            jackpot_date = slash_date(_text(el, "jackpotdate"))
            if jackpot_date is None:
                problems.append(f"{name}: can't read the next draw date "
                                f"“{_text(el, 'jackpotdate')}”; left out.")
                complete = False
            elif jackpot_date == draw_date:
                # The draw's own date: PA has posted the numbers but not yet
                # moved the next draw on. This feed is read every ten minutes,
                # so that's no news (a Telegram and a "fixed" note at every
                # draw). It's left out until it moves; the TVs show no "Next
                # Drawing" meanwhile, rather than one that's already over.
                jackpot_date = None
            elif not next_draw_fits(draw_date, jackpot_date):
                problems.append(f"{name}: the next draw date “{_text(el, 'jackpotdate')}” "
                                f"isn't within a week after the draw date "
                                f"“{_text(el, 'drawdate')}”; left out.")
                jackpot_date = None
                complete = False
        jackpot_text = _text(el, "jackpotamount")
        cash_text = _text(el, "cashvalue")
        draws.append(Draw(
            game_id=game_id, title=title, draw_date=draw_date,
            numbers=main, extras=extras,
            jackpot_date=jackpot_date,
            jackpot_text=jackpot_text, jackpot_amount=money_amount(jackpot_text),
            cash_value_text=cash_text, cash_value_amount=money_amount(cash_text),
            raw=_raw(el), position=position, source=PA_FEED,
        ))
    ids = [d.game_id for d in draws]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        # Two different entries for one game: which one is right can't be told.
        problems.append(f"game {', '.join(dupes)} is listed twice; left out.")
        draws = [d for d in draws if d.game_id not in dupes]
        complete = False
    return Reading(draws, problems, complete, order)


def parse_feed(xml_text: str | bytes) -> list[Draw]:
    """PA's feed -> one :class:`Draw` per game, in the feed's order.

    Strict: raises :class:`FeedError` if any game can't be read exactly. (The
    scheduled job uses :func:`read_feed`, which keeps the games that do read
    and reports the rest.) A new extra-ball label is not an error: it's kept.
    """
    reading = read_feed(xml_text)
    if not reading.complete:
        raise FeedError("PA's number feed: " + " ".join(reading.problems))
    return reading.draws


# --------------------------------------------------------------------------- #
# PA's site data (since PA's new site, Dec 14 2026)
# --------------------------------------------------------------------------- #

# PA's new site dropped the XML feed (it answers 404) and shows its numbers from
# its own data instead: ``/api/v1/lottery/drawings/latest``, a JSON list with
# the latest drawing of every game. Each game keeps the id PA's feed gave it, so
# the draws saved before carry on, and so do the TVs' games.json and the
# Powerball/Mega Millions comparison. A game PA adds later goes by its name in
# PA's data (its "alias").
API_GAMES = {
    "pick2day": ("31", "PICK 2 (Day)"), "pick2evening": ("27", "PICK 2 (Evening)"),
    "pick3day": ("32", "PICK 3 (Day)"), "pick3evening": ("28", "PICK 3 (Evening)"),
    "pick4day": ("33", "PICK 4 (Day)"), "pick4evening": ("29", "PICK 4 (Evening)"),
    "pick5day": ("34", "PICK 5 (Day)"), "pick5evening": ("30", "PICK 5 (Evening)"),
    "treasurehunt": ("7", "Treasure Hunt"), "cash5": ("8", "Cash 5"),
    "match6": ("11", "Match 6"), "powerball": (POWERBALL, "Powerball"),
    "megamillions": (MEGA_MILLIONS, "Mega Millions"),
    "millionaireforlife": ("37", "Millionaire for Life"),
    "powerballdoubleplay": ("36", "Powerball Double Play"),
    "powerballxo": ("38", "Powerball Xs & Os"),
}


def _api_id(alias: str) -> str:
    """The id a game PA adds later is saved under: its name in PA's data, cut
    to what the database holds (16) with a short fingerprint of the whole name
    kept, so two long names can't end up as one."""
    if len(alias) <= 16:
        return alias
    import hashlib
    return alias[:11] + "-" + hashlib.sha1(alias.encode()).hexdigest()[:4]


def _whole(n) -> bool:
    return isinstance(n, int) and not isinstance(n, bool)


def _iso_date(text) -> str | None:
    """``"2026-12-14"`` -> itself, when it's a real date; anything else -> None."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _money_text(text) -> str | None:
    return " ".join(text.split()) if isinstance(text, str) and text.strip() else None


def _top_prize(game: dict) -> str | None:
    """The top row of the game's prize table (Millionaire for Life: "$1,000,000
    A Year For Life"), which is what PA's feed gave as its jackpot."""
    for section in game.get("payoutSections") or []:
        for row in (section or {}).get("rows") or []:
            return _money_text((row or {}).get("amountDefault"))
    return None


def _first_tag(text: str) -> str:
    m = re.match(r"\s*<\s*([A-Za-z!][\w:-]*)", text)
    return f"<{m.group(1)}>" if m else repr(text.strip()[:12])


def _api_draw(entry, position: int) -> tuple[Draw | None, list[str], str | None]:
    """One entry of PA's data -> its draw (None when it's left out), the notes
    on it, and its game id."""
    game = entry.get("game") if isinstance(entry, dict) else None
    alias = game.get("alias") if isinstance(game, dict) else None
    if not isinstance(alias, str) or not alias.strip():
        return None, [f"entry {position + 1}: it has no game name; left out."], None
    game_id, title = API_GAMES.get(alias, (_api_id(alias), game.get("displayName") or alias))
    if not isinstance(title, str) or not title.strip():
        title = alias
    if game.get("closed") is True:
        return None, [], None                   # a game PA no longer draws
    drawing = entry.get("latestDrawing")
    if not isinstance(drawing, dict):
        return None, [f"{title}: it has no drawing; left out."], game_id
    draw_date = _iso_date(drawing.get("date"))
    if draw_date is None:
        return None, [f"{title}: can't read the draw date “{drawing.get('date')}”; left out."], game_id

    spec = game.get("mainNumbers") if isinstance(game.get("mainNumbers"), dict) else {}
    lo, hi, count = spec.get("min"), spec.get("max"), spec.get("count")
    main = drawing.get("mainNumbers")
    if not (_whole(lo) and _whole(hi) and _whole(count) and isinstance(main, list)
            and len(main) == count and main and all(_whole(n) and lo <= n <= hi for n in main)):
        return None, [f"{title}: can't read the winning numbers “{main}”; left out."], game_id
    # As PA's feed wrote them: two digits ("05") but on the PICK games ("7").
    width = 2 if hi >= 10 else 1

    def shown(n) -> str:
        return f"{n:0{width}d}"

    extras: list[dict] = []
    notes: list[str] = []
    for key in ("bonus", "multiplier"):
        value, ball = drawing.get(key), game.get(key)
        if value is None:
            continue
        code = ball.get("abbreviation") if isinstance(ball, dict) else None
        allowed = (ball.get("options") if key == "multiplier" else None) if isinstance(ball, dict) else None
        lo_b = ball.get("min") if isinstance(ball, dict) and _whole(ball.get("min")) else 0
        hi_b = ball.get("max") if isinstance(ball, dict) and _whole(ball.get("max")) else None
        if not isinstance(code, str) or not code.strip() or not _whole(value) or value < 0 or (
                isinstance(allowed, list) and allowed and value not in allowed) or (
                key == "bonus" and hi_b is not None and not lo_b <= value <= hi_b):
            return None, [f"{title}: can't read its {key} ball “{value}”; left out."], game_id
        code = code.strip()
        if code not in EXTRA_NAMES:
            # The label is what's new, so it's written outside the quotes, as
            # with PA's feed: one note however its value changes.
            notes.append(f"{title}: a new kind of extra ball, {code}. "
                         f"It's shown as “{code}” until it's given a name.")
        extras.append({"code": code, "label": EXTRA_NAMES.get(code, code), "value": shown(value)})
    wild = drawing.get("wildBall")
    if wild is not None:
        if not _whole(wild) or not 0 <= wild <= 9:
            return None, [f"{title}: can't read its Wild Ball “{wild}”; left out."], game_id
        extras.append({"code": "WB", "label": EXTRA_NAMES["WB"], "value": shown(wild)})

    # The jackpot, placed as PA's feed placed it: the annuity jackpot with the
    # cash value beside it (Powerball, Mega Millions); the one amount PA gives
    # (Cash 5, Match 6...); Double Play's top prize as its cash value; and
    # Millionaire for Life's "$1,000,000 A Year For Life".
    jackpot = drawing.get("jackpot") if isinstance(drawing.get("jackpot"), dict) else {}
    value, annuity = _money_text(jackpot.get("value")), _money_text(jackpot.get("annuity"))
    shape = (game.get("jackpot") or {}).get("shape") if isinstance(game.get("jackpot"), dict) else None
    jackpot_text = cash_text = None
    if annuity:
        jackpot_text, cash_text = annuity, value
    elif shape == "topPrize":
        # A fixed top prize, given by PA as the drawing's value or (some days
        # not) only in its prize table. Placed by what it is, not by which of
        # the two PA filled in that day: a dollar amount as the cash value (as
        # PA's feed gave Double Play's $10,000,000), one in words as the
        # jackpot ("$1,000,000 A Year For Life").
        top = value or _top_prize(game)
        if money_amount(top) is not None:
            cash_text = top
        else:
            jackpot_text = top
    else:
        jackpot_text = value

    jackpot_date = None
    raw_next = jackpot.get("nextJackpotDate")
    if isinstance(raw_next, str) and not raw_next.strip():
        raw_next = None                         # empty: no next draw yet, as in PA's feed
    if raw_next is not None:
        jackpot_date = _iso_date(raw_next)
        if jackpot_date is None:
            notes.append(f"{title}: can't read the next draw date “{raw_next}”; left out.")
        elif jackpot_date == draw_date:
            jackpot_date = None                 # not moved on yet (see read_feed)
        elif not next_draw_fits(draw_date, jackpot_date):
            notes.append(f"{title}: the next draw date “{raw_next}” isn't within a week "
                         f"after the draw date “{drawing.get('date')}”; left out.")
            jackpot_date = None
    raw = json.dumps({"game": alias, "latestDrawing": drawing}, sort_keys=True,
                     separators=(",", ":"))
    return Draw(
        game_id=game_id, title=title, draw_date=draw_date,
        numbers=[shown(n) for n in main], extras=extras,
        jackpot_date=jackpot_date,
        jackpot_text=jackpot_text, jackpot_amount=money_amount(jackpot_text),
        cash_value_text=cash_text, cash_value_amount=money_amount(cash_text),
        raw=raw, position=position, source=PA_FEED,
    ), notes, game_id


def read_api(body: str | bytes) -> Reading:
    """Every game in PA's site data (``/api/v1/lottery/drawings/latest``) that
    reads exactly, in PA's order, read into the same :class:`Draw` as PA's feed
    was, plus a note for each game or value left out and each new extra-ball
    label. Same rules as :func:`read_feed`: nothing is guessed.

    Raises :class:`FeedError` when the document itself can't be read (not JSON,
    not a list of games, or no games at all).
    """
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    text = text.lstrip("﻿")
    try:
        entries = json.loads(text)
    except ValueError as e:
        raise FeedError(f"PA's number feed isn't readable any more: it starts with "
                        f"{_first_tag(text)}, not a list of games.") from e
    if not isinstance(entries, list):
        raise FeedError("PA's number feed changed shape: it isn't a list of games.")
    if not entries:
        raise FeedError("PA's number feed has no games in it.")
    draws: list[Draw] = []
    problems: list[str] = []
    complete = True
    order: list[str] = []
    for position, entry in enumerate(entries):
        try:
            d, notes, game_id = _api_draw(entry, position)
        except (TypeError, ValueError, AttributeError, KeyError) as e:
            # Something in one game's entry of a kind PA never sent: that game
            # is left out, never the whole reading (the job would stop and the
            # TVs keep every game's old numbers).
            game = entry.get("game") if isinstance(entry, dict) else None
            alias = game.get("alias") if isinstance(game, dict) else None
            game_id, title = API_GAMES.get(alias, (_api_id(alias), alias)) if isinstance(
                alias, str) else (None, f"entry {position + 1}")
            d, notes = None, [f"{title}: part of it can't be read ({type(e).__name__}); left out."]
        if game_id and game_id not in order:
            order.append(game_id)
        for note in notes:
            problems.append(note)
            if note.endswith("left out."):
                complete = False
        if d is not None:
            draws.append(d)
    ids = [d.game_id for d in draws]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        problems.append(f"game {', '.join(dupes)} is listed twice; left out.")
        draws = [d for d in draws if d.game_id not in dupes]
        complete = False
    return Reading(draws, problems, complete, order)


def parse_api(body: str | bytes) -> list[Draw]:
    """Like :func:`parse_feed`, for PA's site data: strict."""
    reading = read_api(body)
    if not reading.complete:
        raise FeedError("PA's number feed: " + " ".join(reading.problems))
    return reading.draws


# --------------------------------------------------------------------------- #
# The old scraper's lottery.json
# --------------------------------------------------------------------------- #

def _long_date(text: str, fmt: str) -> str | None:
    try:
        return datetime.strptime(text.strip(), fmt).date().isoformat()
    except (ValueError, AttributeError):
        return None


def _drawing_date(text) -> str | None:
    """``"October 27, 2026 Drawing"`` -> ``"2026-10-27"``."""
    if not isinstance(text, str) or not text.strip().endswith(" Drawing"):
        return None
    return _long_date(text.strip()[: -len(" Drawing")], "%B %d, %Y")


def _next_drawing(text) -> str | None:
    """``"Friday, October 30, 2026"`` -> ``"2026-10-30"`` (the weekday must agree)."""
    if not isinstance(text, str):
        return None
    iso = _long_date(text, "%A, %B %d, %Y")
    if iso is None:
        return None
    weekday = text.split(",", 1)[0].strip().lower()
    return iso if date.fromisoformat(iso).strftime("%A").lower() == weekday else None


def _shown(value) -> str:
    """A value from the old scraper's file, as a note quotes it."""
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value)


def read_old_scraper(json_text: str | bytes) -> Reading:
    """Powerball (12) and Mega Millions (15) from the old scraper's file.

    ``numbers`` is five main numbers then the bonus ball. Numbers are written
    two digits wide, like PA's feed (3 -> "03"). A jackpot is kept only when it
    is an amount: the old scraper writes "Unavailable" when powerball.com has no
    jackpot line for it to read, and still writes the file.
    """
    if isinstance(json_text, str):
        json_text = json_text.lstrip("\ufeff")
    try:
        data = json.loads(json_text)
    except ValueError as e:
        raise FeedError("The old scraper's lottery.json isn't readable JSON any more.") from e
    if not isinstance(data, dict):
        raise FeedError("The old scraper's lottery.json changed shape.")
    draws: list[Draw] = []
    problems: list[str] = []
    complete = True
    for key, (game_id, title, bonus) in OLD_GAMES.items():
        entry = data.get(key)
        if not isinstance(entry, dict):
            problems.append(f"{title}: missing from the old scraper's file.")
            complete = False
            continue
        nums = entry.get("numbers")
        if (not isinstance(nums, list) or len(nums) != 6
                or not all(type(n) is int and 1 <= n <= 99 for n in nums)):
            problems.append(f"{title}: the old scraper's numbers “{_shown(nums)}” aren't "
                            f"five numbers and a bonus ball; left out.")
            complete = False
            continue
        draw_date = _drawing_date(entry.get("date"))
        if draw_date is None:
            problems.append(f"{title}: can't read the old scraper's draw date "
                            f"“{_shown(entry.get('date'))}”; left out.")
            complete = False
            continue
        next_date = None
        if entry.get("nextDrawing"):
            next_date = _next_drawing(entry.get("nextDrawing"))
            if next_date is None:
                problems.append(f"{title}: can't read the old scraper's next draw "
                                f"“{_shown(entry.get('nextDrawing'))}”; left out.")
                complete = False
            elif not next_draw_fits(draw_date, next_date):
                problems.append(f"{title}: the old scraper's next draw "
                                f"“{_shown(entry.get('nextDrawing'))}” isn't within a week "
                                f"after its draw “{_shown(entry.get('date'))}”; left out.")
                next_date = None
                complete = False
        jackpot = entry.get("nextJackpot")
        jackpot = " ".join(jackpot.split()) if isinstance(jackpot, str) and jackpot.strip() else None
        if (jackpot is not None and millions_amount(jackpot) is None
                and not re.match(r"\$\d", jackpot)):
            # "Unavailable", or whatever line it landed on after a page change:
            # not a jackpot, so never one to put on the TVs.
            problems.append(f"{title}: the old scraper has no jackpot (“{jackpot}”); left out.")
            complete = False
            jackpot = None
        draws.append(Draw(
            game_id=game_id, title=title, draw_date=draw_date,
            numbers=[f"{n:02d}" for n in nums[:5]],
            extras=[{"code": bonus, "label": EXTRA_NAMES[bonus], "value": f"{nums[5]:02d}"}],
            jackpot_date=next_date,
            jackpot_text=jackpot, jackpot_amount=millions_amount(jackpot),
            raw=json.dumps(entry, sort_keys=True), position=None, source=OLD_SCRAPER,
        ))
    return Reading(draws, problems, complete)


def parse_old_scraper(json_text: str | bytes) -> list[Draw]:
    """The old scraper's ``lottery.json`` -> Powerball and Mega Millions draws.

    Strict, like :func:`parse_feed`: raises :class:`FeedError` if either game
    can't be read exactly.
    """
    reading = read_old_scraper(json_text)
    if not reading.complete:
        raise FeedError("The old scraper's lottery.json: " + " ".join(reading.problems))
    return reading.draws
