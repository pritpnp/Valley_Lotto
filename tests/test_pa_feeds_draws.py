"""PA's number feed and the old scraper's lottery.json, read exactly or not at all.

Uses the real files fetched on 2026-10-28 (tests/fixtures/pa/).
"""

from pathlib import Path

import pytest

from lottery_tracker.pa_feeds import draws
from lottery_tracker.pa_feeds.draws import Draw, FeedError

PA = Path(__file__).parent / "fixtures" / "pa"
FEED = (PA / "game-number-feed_2026-10-28.xml").read_bytes()
OLD = (PA / "old-scraper-lottery_2026-10-28.json").read_text()

WB7 = [{"code": "WB", "label": "Wild Ball", "value": "7"}]

# Every game in the real feed, as it must be read:
# id, title, draw date, numbers, extras, next draw, jackpot text, amount, cash text, amount
EXPECTED = [
    ("31", "PICK 2 (Day)", "2026-10-28", ["7", "3"], WB7, None, None, None, None, None),
    ("27", "PICK 2 (Evening)", "2026-10-28", ["7", "0"], WB7, None, None, None, None, None),
    ("32", "PICK 3 (Day)", "2026-10-28", ["3", "3", "1"], WB7, None, None, None, None, None),
    ("28", "PICK 3 (Evening)", "2026-10-28", ["5", "9", "5"], WB7, None, None, None, None, None),
    ("33", "PICK 4 (Day)", "2026-10-28", ["1", "9", "2", "3"], WB7, None, None, None, None, None),
    ("29", "PICK 4 (Evening)", "2026-10-28", ["2", "1", "5", "7"], WB7, None, None, None, None, None),
    ("34", "PICK 5 (Day)", "2026-10-28", ["1", "1", "2", "5", "5"], WB7, None, None, None, None, None),
    ("30", "PICK 5 (Evening)", "2026-10-28", ["1", "2", "0", "6", "2"], WB7, None, None, None, None, None),
    ("7", "Treasure Hunt", "2026-10-28", ["08", "09", "19", "20", "23"], [],
     "2026-10-29", "$52,000", 52000.0, None, None),
    ("8", "Cash 5", "2026-10-28", ["05", "11", "15", "18", "35"], [],
     "2026-10-29", "$1,700,000", 1700000.0, None, None),
    ("11", "Match 6", "2026-10-28", ["01", "03", "19", "22", "39", "45"], [],
     "2026-10-29", "$950,000", 950000.0, None, None),
    ("12", "Powerball", "2026-10-26", ["18", "26", "49", "50", "54"],
     [{"code": "PB", "label": "Powerball", "value": "01"},
      {"code": "PP", "label": "Power Play", "value": "03"}],
     "2026-10-28", "$716,000,000", 716000000.0, "$307,200,000", 307200000.0),
    ("15", "Mega Millions", "2026-10-27", ["14", "19", "21", "45", "67"],
     [{"code": "MB", "label": "Mega Ball", "value": "03"}],
     "2026-10-30", "$463,000,000", 463000000.0, "$194,900,000", 194900000.0),
    ("37", "Millionaire for Life", "2026-10-27", ["13", "21", "22", "23", "33"],
     [{"code": "Mill Ball", "label": "Millionaire Ball", "value": "03"}],
     "2026-10-28", "$1,000,000 A Year For Life", None, None, None),
    ("36", "Powerball Double Play", "2026-10-26", ["05", "11", "14", "24", "59"],
     [{"code": "PB", "label": "Powerball", "value": "08"}],
     "2026-10-28", None, None, "$10,000,000", 10000000.0),
    ("38", "Powerball Xs & Os", "2026-10-25", ["05", "08", "09", "12", "17", "22", "24", "28"], [],
     "2026-11-01", "$2,000,000", 2000000.0, None, None),
]


def _feed(*games: str) -> str:
    return '<?xml version="1.0" encoding="utf-8"?><games>' + "".join(games) + "</games>"


def _game(id="99", title="Test Game", drawdate="10/28/2026", numbers="01 02 03",
          jackpotdate="", jackpot="", cash="") -> str:
    def el(tag, text):
        return f"<{tag}>{text}</{tag}>" if text else f"<{tag} />"
    return (f'<game id="{id}">{el("title", title)}{el("drawdate", drawdate)}'
            f'{el("numbers", numbers)}{el("jackpotdate", jackpotdate)}'
            f'{el("jackpotamount", jackpot)}{el("cashvalue", cash)}</game>')


# --- the real feed --------------------------------------------------------------

def test_every_game_in_the_real_feed_is_read_exactly():
    got = draws.parse_feed(FEED)
    assert len(got) == 16
    for position, (d, want) in enumerate(zip(got, EXPECTED)):
        (gid, title, date, numbers, extras, nxt, jtext, jamount, ctext, camount) = want
        assert (d.game_id, d.title, d.draw_date, d.numbers, d.extras) == (gid, title, date, numbers, extras)
        assert (d.jackpot_date, d.jackpot_text, d.jackpot_amount) == (nxt, jtext, jamount), title
        assert (d.cash_value_text, d.cash_value_amount) == (ctext, camount), title
        assert d.position == position and d.source == "pa_feed"


def test_the_real_feed_reads_with_nothing_to_report():
    reading = draws.read_feed(FEED)
    assert reading.complete and reading.problems == []
    assert reading.order == [g[0] for g in EXPECTED]


def test_raw_keeps_the_game_entry_as_published():
    pb = draws.parse_feed(FEED)[11]
    assert pb.raw.startswith('<game id="12"><title>Powerball</title>')
    assert "<numbers>18 26 49 50 54 PB: 01 PP: 03</numbers>" in pb.raw
    assert pb.raw.endswith("</game>")
    assert "Xs &amp; Os" in draws.parse_feed(FEED)[15].raw      # still valid XML


def test_the_byte_order_mark_is_handled():
    assert FEED.startswith(b"\xef\xbb\xbf")                    # the real file has one
    text = FEED.decode("utf-8")                                # BOM kept as
    assert text.startswith("\ufeff")
    assert [d.game_id for d in draws.parse_feed(text)] == [g[0] for g in EXPECTED]
    assert len(draws.parse_feed(FEED.decode("utf-8-sig"))) == 16    # and without it


def test_empty_elements_mean_none():
    d = draws.parse_feed(_feed(_game()))[0]
    assert (d.jackpot_date, d.jackpot_text, d.jackpot_amount) == (None, None, None)
    assert (d.cash_value_text, d.cash_value_amount) == (None, None)
    # whitespace only is empty too
    d = draws.parse_feed(_feed(_game(jackpot="   ")))[0]
    assert d.jackpot_text is None


def test_leading_zeros_are_kept():
    d = draws.parse_feed(_feed(_game(numbers="01 02 09 PB: 04")))[0]
    assert d.numbers == ["01", "02", "09"] and d.extra("PB") == "04"


# --- extras ---------------------------------------------------------------------

def test_known_extra_labels_get_readable_names():
    d = draws.parse_feed(_feed(_game(numbers="1 2 3 WB: 4 PB: 05 PP: 2 MB: 06 Mill Ball: 07")))[0]
    assert [(e["code"], e["label"], e["value"]) for e in d.extras] == [
        ("WB", "Wild Ball", "4"), ("PB", "Powerball", "05"), ("PP", "Power Play", "2"),
        ("MB", "Mega Ball", "06"), ("Mill Ball", "Millionaire Ball", "07")]


def test_an_unknown_extra_label_is_kept_and_reported():
    reading = draws.read_feed(_feed(_game(title="Cash Pop", numbers="05 11 Bonus Ball: 04")))
    d = reading.draws[0]
    assert d.numbers == ["05", "11"]
    assert d.extras == [{"code": "Bonus Ball", "label": "Bonus Ball", "value": "04"}]
    assert reading.complete                        # nothing was left out
    assert len(reading.problems) == 1
    assert "Cash Pop" in reading.problems[0] and "Bonus Ball" in reading.problems[0]
    assert draws.parse_feed(_feed(_game(numbers="05 11 Bonus Ball: 04")))   # not an error


# --- anything that can't be read exactly is left out ------------------------------

@pytest.mark.parametrize("numbers", [
    "18 26 49 50 54 PB 01",          # label without a colon
    "18 26 4x 50 54",                # not a number
    "18, 26, 49, 50, 54",            # commas
    "18 26 49 50 154",               # three digits
    "PB: 01",                        # no main numbers
    "",                              # nothing at all
    "18 26 49 50 54 PB: 01 PB: 02",  # the same ball twice
    "18 26 49 50 54 PB: 012",        # bonus too long
    "18 26 49 50 54 PB: ",           # bonus missing
    "18 26 49 50 54 PB: 01 junk",    # trailing text
    "18 26 49 50 54 2X: 01",         # label that isn't a word
])
def test_a_malformed_numbers_string_is_rejected(numbers):
    feed = _feed(_game(id="12", title="Powerball", numbers=numbers), _game(id="8", title="Cash 5"))
    reading = draws.read_feed(feed)
    assert [d.game_id for d in reading.draws] == ["8"]           # the rest still read
    assert not reading.complete
    assert any("Powerball" in p and "left out" in p for p in reading.problems)
    assert reading.order == ["12", "8"]                          # its place is kept
    with pytest.raises(FeedError):
        draws.parse_feed(feed)


@pytest.mark.parametrize("drawdate", ["13/45/2026", "2026-10-28", "10/28/26", "02/30/2026", ""])
def test_a_bad_draw_date_is_rejected(drawdate):
    reading = draws.read_feed(_feed(_game(drawdate=drawdate)))
    assert reading.draws == [] and not reading.complete
    with pytest.raises(FeedError):
        draws.parse_feed(_feed(_game(drawdate=drawdate)))


def test_a_bad_next_draw_date_is_left_out_not_guessed():
    reading = draws.read_feed(_feed(_game(jackpotdate="Thursday", jackpot="$1,000")))
    d = reading.draws[0]
    assert d.jackpot_date is None and d.jackpot_amount == 1000.0
    assert not reading.complete and "next draw" in reading.problems[0]


def test_a_game_without_an_id_or_name_is_left_out():
    reading = draws.read_feed(_feed(_game(id=""), _game(id="5", title="")))
    assert reading.draws == [] and len(reading.problems) == 2


def test_a_game_listed_twice_is_left_out():
    reading = draws.read_feed(_feed(_game(id="8", numbers="1 2"), _game(id="8", numbers="3 4"),
                                    _game(id="9")))
    assert [d.game_id for d in reading.draws] == ["9"]
    assert "twice" in reading.problems[0]


@pytest.mark.parametrize("text", [
    "<html><body>Service unavailable</body></html>",   # an error page
    "not xml at all",
    '<?xml version="1.0"?><games></games>',             # no games
    '<?xml version="1.0"?><games><game id="1">',        # cut off
    b'<?xml version="1.0" encoding="bogus"?><games><game id="1" /></games>',   # unknown encoding
])
def test_a_document_that_isnt_the_feed_fails_loudly(text):
    with pytest.raises(FeedError):
        draws.read_feed(text)


@pytest.mark.parametrize("doctype", [
    # Entities that expand into each other (a "billion laughs", kept small here)
    '<!DOCTYPE games [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>',
    '<!DOCTYPE games [<!ENTITY x SYSTEM "file:///etc/passwd">]>',   # a file from the machine
    '<!doctype games SYSTEM "http://example.com/games.dtd">',
])
def test_a_feed_that_declares_entities_is_refused_not_expanded(doctype):
    # PA's feed has no DOCTYPE. One showing up is refused before any entity
    # in it is expanded, whatever XML library is installed.
    text = ('<?xml version="1.0" encoding="utf-8"?>' + doctype
            + "<games>" + _game(title="&b;" if "ENTITY a" in doctype else "Test") + "</games>")
    with pytest.raises(FeedError, match="document type"):
        draws.read_feed(text)
    with pytest.raises(FeedError, match="document type"):
        draws.read_feed("﻿" + text)
    with pytest.raises(FeedError, match="document type"):
        draws.read_feed(text.encode("utf-8"))


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_document_type_is_refused_in_any_encoding(encoding):
    # In UTF-16 "<!DOCTYPE" isn't those bytes, so looking for the text wasn't
    # enough: the XML reader decodes it and would have expanded the entities.
    text = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE games [<!ENTITY a "aaaaaaaaaa">'
            '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><games>' + _game(title="&b;")
            + "</games>")
    with pytest.raises(FeedError, match="document type"):
        draws.read_feed(text.encode(encoding))
    # the same feed without the document type still reads, in that encoding
    plain = text.replace(text[text.index("<!DOCTYPE"):text.index("<games>")], "")
    assert draws.read_feed(plain.replace("&b;", "Test").encode(encoding)).draws[0].title == "Test"


# --- strict money ----------------------------------------------------------------

@pytest.mark.parametrize("text,amount", [
    ("$716,000,000", 716000000.0),
    ("$52,000", 52000.0),
    ("$5", 5.0),
    ("$1000", 1000.0),
    ("$1,234.50", 1234.5),
    (" $950,000 ", 950000.0),
    ("$1,000,000 A Year For Life", None),
    ("$1,00,000", None),
    ("$12,34", None),
    ("716000000", None),
    ("$ 5", None),
    ("$1,000.5", None),
    ("$716 Million", None),
    ("", None),
    (None, None),
])
def test_money_is_read_strictly(text, amount):
    assert draws.money_amount(text) == amount


@pytest.mark.parametrize("text,amount", [
    ("$463 Million", 463000000.0),
    ("$716 Million", 716000000.0),
    ("$1.5 Billion", 1500000000.0),
    ("$1.23 billion", 1230000000.0),
    ("$463M", None),
    ("$463,000,000", None),
    ("About $463 Million", None),
    ("$463 Million (est.)", None),
    ("", None),
])
def test_the_old_scrapers_jackpots_are_read_strictly(text, amount):
    assert draws.millions_amount(text) == amount


# --- the old scraper's lottery.json ------------------------------------------------

def test_the_old_scrapers_real_file_is_read_exactly():
    got = {d.game_id: d for d in draws.parse_old_scraper(OLD)}
    assert set(got) == {"12", "15"}
    pb, mm = got["12"], got["15"]
    assert pb == Draw(game_id="12", title="Powerball", draw_date="2026-10-26",
                      numbers=["18", "26", "49", "50", "54"],
                      extras=[{"code": "PB", "label": "Powerball", "value": "01"}],
                      jackpot_date="2026-10-28", jackpot_text="$716 Million",
                      jackpot_amount=716000000.0, raw=pb.raw, position=None, source="old_scraper")
    assert mm == Draw(game_id="15", title="Mega Millions", draw_date="2026-10-27",
                      numbers=["14", "19", "21", "45", "67"],
                      extras=[{"code": "MB", "label": "Mega Ball", "value": "03"}],
                      jackpot_date="2026-10-30", jackpot_text="$463 Million",
                      jackpot_amount=463000000.0, raw=mm.raw, position=None, source="old_scraper")
    assert '"nextJackpot": "$716 Million"' in pb.raw


def test_the_old_scraper_agrees_with_pa_on_the_same_draws():
    pa = {d.game_id: d for d in draws.parse_feed(FEED)}
    for old in draws.parse_old_scraper(OLD):
        same = pa[old.game_id]
        assert old.draw_date == same.draw_date and old.numbers == same.numbers
        assert old.extras[0] == same.extras[0]
        assert old.jackpot_amount == same.jackpot_amount and old.jackpot_date == same.jackpot_date


def test_the_old_scrapers_file_with_a_bom():
    assert len(draws.parse_old_scraper("\ufeff" + OLD)) == 2
    assert len(draws.parse_old_scraper(b"\xef\xbb\xbf" + OLD.encode())) == 2


def _old(**pb):
    import json
    base = {"numbers": [18, 26, 49, 50, 54, 1], "date": "October 26, 2026 Drawing",
            "nextDrawing": "Wednesday, October 28, 2026", "nextJackpot": "$716 Million"}
    base.update(pb)
    mm = {"numbers": [14, 19, 21, 45, 67, 3], "date": "October 27, 2026 Drawing",
          "nextDrawing": "Friday, October 30, 2026", "nextJackpot": "$463 Million"}
    return json.dumps({"powerball": base, "megaMillions": mm})


@pytest.mark.parametrize("change", [
    {"numbers": [18, 26, 49, 50, 54]},                # no bonus ball
    {"numbers": [18, 26, 49, 50, 54, 1, 2]},          # one too many
    {"numbers": ["18", "26", "49", "50", "54", "1"]},  # text, not numbers
    {"numbers": [18, 26, 49, 50, 54, True]},
    {"numbers": [18, 26, 49, 50, 0, 1]},
    {"date": "10/26/2026"},
    {"date": "October 26, 2026"},                     # no "Drawing"
    {"date": None},
])
def test_an_old_scraper_entry_that_cant_be_read_is_left_out(change):
    reading = draws.read_old_scraper(_old(**change))
    assert [d.game_id for d in reading.draws] == ["15"]
    assert not reading.complete and "Powerball" in reading.problems[0]
    with pytest.raises(FeedError):
        draws.parse_old_scraper(_old(**change))


def test_an_old_scraper_next_draw_with_the_wrong_weekday_is_left_out():
    reading = draws.read_old_scraper(_old(nextDrawing="Thursday, October 28, 2026"))
    pb = [d for d in reading.draws if d.game_id == "12"][0]
    assert pb.jackpot_date is None and not reading.complete


def test_an_old_scraper_next_draw_with_the_wrong_year_is_left_out_and_reported():
    # The old scraper builds the next draw's date with the current year, so on
    # Dec 29-31 Friday, January 1 comes out as January 1 of the year that's
    # ending (its weekday worked out from that same wrong date). A next draw
    # before the draw itself would put "Results coming soon" on the TVs.
    import json
    mm = {"numbers": [14, 19, 21, 45, 67, 3], "date": "December 29, 2026 Drawing",
          "nextDrawing": "Thursday, January 1, 2026", "nextJackpot": "$463 Million"}
    reading = draws.read_old_scraper(json.dumps(
        {"powerball": json.loads(_old())["powerball"], "megaMillions": mm}))
    mega = [d for d in reading.draws if d.game_id == "15"][0]
    assert mega.jackpot_date is None
    assert mega.numbers == ["14", "19", "21", "45", "67"] and mega.jackpot_text == "$463 Million"
    assert not reading.complete and len(reading.problems) == 1
    assert "Mega Millions" in reading.problems[0]
    assert "“Thursday, January 1, 2026”" in reading.problems[0]
    assert "“December 29, 2026 Drawing”" in reading.problems[0]
    with pytest.raises(FeedError):
        draws.parse_old_scraper(json.dumps({"powerball": json.loads(_old())["powerball"],
                                            "megaMillions": mm}))


@pytest.mark.parametrize("next_drawing,ok", [
    ("Monday, October 26, 2026", False),       # the same day as the draw
    ("Tuesday, October 27, 2026", True),       # the next day
    ("Monday, November 2, 2026", True),        # a week later: a weekly game's next draw
    ("Tuesday, November 3, 2026", False),      # more than a week later
    ("Sunday, October 25, 2026", False),       # before the draw
])
def test_an_old_scraper_next_draw_must_be_within_a_week_after_the_draw(next_drawing, ok):
    reading = draws.read_old_scraper(_old(nextDrawing=next_drawing))
    pb = [d for d in reading.draws if d.game_id == "12"][0]
    assert (pb.jackpot_date is not None) == ok
    assert reading.complete == ok and (reading.problems == []) == ok


@pytest.mark.parametrize("jackpotdate,ok", [
    ("10/29/2026", True),
    ("11/04/2026", True),                      # a week later, like Powerball Xs & Os
    ("11/05/2026", False),
    ("10/27/2026", False),
    ("01/01/2026", False),                     # the wrong year
])
def test_pas_next_draw_date_must_be_within_a_week_after_the_draw(jackpotdate, ok):
    reading = draws.read_feed(_feed(_game(drawdate="10/28/2026", jackpotdate=jackpotdate,
                                          jackpot="$1,000")))
    d = reading.draws[0]
    assert (d.jackpot_date is not None) == ok
    assert d.jackpot_amount == 1000.0 and d.numbers == ["01", "02", "03"]   # the rest is kept
    assert reading.complete == ok
    if not ok:
        assert len(reading.problems) == 1
        assert f"“{jackpotdate}”" in reading.problems[0] and "“10/28/2026”" in reading.problems[0]


def test_pas_next_draw_date_on_the_draw_day_itself_is_left_out_quietly():
    # Right after a draw PA may post the numbers before it moves the next draw
    # on. The feed is read every ten minutes, so reporting that would be a
    # Telegram (and a "fixed" note) at every draw. Nothing on the TVs says the
    # next draw is a draw that's already over, either.
    reading = draws.read_feed(_feed(_game(drawdate="10/28/2026", jackpotdate="10/28/2026",
                                          jackpot="$716,000,000")))
    d = reading.draws[0]
    assert d.jackpot_date is None and d.jackpot_amount == 716000000.0
    assert reading.complete and reading.problems == []


def test_an_old_scraper_jackpot_that_isnt_millions_keeps_its_text():
    pb = [d for d in draws.read_old_scraper(_old(nextJackpot="$20 Million Annuity")).draws
          if d.game_id == "12"][0]
    assert pb.jackpot_text == "$20 Million Annuity" and pb.jackpot_amount is None


@pytest.mark.parametrize("jackpot", ["Unavailable", "Cash Value", "Next Drawing", "Estimated"])
def test_an_old_scraper_jackpot_that_isnt_an_amount_is_left_out_and_reported(jackpot):
    # The old scraper writes "Unavailable" when powerball.com has no "estimated
    # jackpot" line, and still writes the file. That's no jackpot, not one to show.
    reading = draws.read_old_scraper(_old(nextJackpot=jackpot))
    pb = [d for d in reading.draws if d.game_id == "12"][0]
    assert pb.jackpot_text is None and pb.jackpot_amount is None
    assert pb.numbers == ["18", "26", "49", "50", "54"]          # the draw itself is kept
    assert pb.jackpot_date == "2026-10-28"
    assert not reading.complete
    assert len(reading.problems) == 1
    assert "Powerball" in reading.problems[0] and "jackpot" in reading.problems[0]
    assert jackpot in reading.problems[0]
    with pytest.raises(FeedError):
        draws.parse_old_scraper(_old(nextJackpot=jackpot))


def test_an_old_scraper_jackpot_that_is_an_amount_is_kept():
    for text, amount in (("$716 Million", 716e6), ("$1.2 Billion", 1.2e9),
                         ("$20 Million Annuity", None)):
        reading = draws.read_old_scraper(_old(nextJackpot=text))
        pb = [d for d in reading.draws if d.game_id == "12"][0]
        assert (pb.jackpot_text, pb.jackpot_amount) == (text, amount)
        assert reading.complete and reading.problems == []


def test_an_old_scraper_file_that_isnt_json_fails_loudly():
    with pytest.raises(FeedError):
        draws.read_old_scraper("<html>404</html>")
    with pytest.raises(FeedError):
        draws.read_old_scraper("[1, 2]")
    reading = draws.read_old_scraper("{}")
    assert reading.draws == [] and len(reading.problems) == 2


# --------------------------------------------------------------------------- #
# PA's site data (/api/v1/lottery/drawings/latest), since PA dropped the XML
# feed with its new site on Dec 14 2026.
# --------------------------------------------------------------------------- #

import json as _json

API_DEC14 = (PA / "lottery-drawings-latest_2026-12-14.json").read_bytes()   # as fetched
API_OCT28 = (PA / "lottery-drawings-latest_2026-10-28.json").read_bytes()   # FEED's draws


def _api(change=None, body=API_DEC14) -> bytes:
    entries = _json.loads(body)
    if change:
        change(entries)
    return _json.dumps(entries).encode()


def _entry(entries, alias):
    return next(e for e in entries if e["game"]["alias"] == alias)


def test_the_site_data_gives_the_same_draws_as_the_old_feed():
    # The draws saved from PA's feed carry on: same ids, same names, numbers
    # written the same way ("05", but "7" on the PICK games), the same extras,
    # jackpots, cash values and next draw dates, in the same order.
    old, new = draws.read_feed(FEED), draws.read_api(API_OCT28)
    assert new.complete and new.problems == [] and new.order == old.order
    fields = ("game_id", "title", "draw_date", "numbers", "extras", "jackpot_date",
              "jackpot_text", "jackpot_amount", "cash_value_text", "cash_value_amount")
    assert [[getattr(d, f) for f in fields] for d in new.draws] == \
           [[getattr(d, f) for f in fields] for d in old.draws]


def test_the_site_data_as_pa_gave_it_on_dec_14():
    reading = draws.read_api(API_DEC14)
    assert reading.complete and reading.problems == [] and len(reading.draws) == 16
    by = {d.game_id: d for d in reading.draws}
    pick2 = by["31"]
    assert (pick2.title, pick2.draw_date, pick2.numbers) == ("PICK 2 (Day)", "2026-12-14", ["0", "2"])
    assert pick2.extras == [{"code": "WB", "label": "Wild Ball", "value": "9"}]
    assert pick2.jackpot_date is None and pick2.jackpot_text is None
    pb = by["12"]
    assert pb.numbers == ["19", "33", "51", "54", "55"] and pb.extra("PB") == "25" and pb.extra("PP") == "02"
    assert (pb.jackpot_text, pb.jackpot_amount) == ("$29,000,000", 29000000.0)
    assert (pb.cash_value_text, pb.jackpot_date) == ("$12,400,000", "2026-12-14")
    mm = by["15"]
    assert mm.extra("MB") == "01" and mm.jackpot_text == "$60,000,000" and mm.cash_value_text == "$25,400,000"
    assert by["36"].jackpot_text is None and by["36"].cash_value_text == "$10,000,000"   # Double Play
    mfl = by["37"]
    assert mfl.extra("Mill Ball") == "05" and mfl.jackpot_text == "$1,000,000 A Year For Life"
    assert mfl.jackpot_amount is None                       # not a plain amount
    assert by["8"].jackpot_text == "$300,000" and by["8"].cash_value_text is None    # Cash 5
    assert by["38"].numbers == ["08", "13", "14", "15", "18", "25", "27", "32"]      # Xs & Os
    assert by["38"].jackpot_date == "2026-12-20"
    assert reading.order[:2] == ["31", "27"] and reading.order[-1] == "38"


@pytest.mark.parametrize("alias,change,why", [
    ("powerball", {"bonus": "25"}, "bonus ball"),
    ("powerball", {"bonus": 27}, "bonus ball"),                 # Powerball runs 1 to 26
    ("powerball", {"multiplier": 7}, "multiplier ball"),        # Power Play is 2, 3, 4, 5 or 10
    ("cash5", {"mainNumbers": [6, 7, 18, 25]}, "winning numbers"),
    ("cash5", {"mainNumbers": [6, 7, 18, 25, 44]}, "winning numbers"),   # Cash 5 runs 1 to 43
    ("cash5", {"mainNumbers": [6, 7, 18, 25, True]}, "winning numbers"),
    ("pick3day", {"wildBall": 10}, "Wild Ball"),
    ("pick3day", {"date": "12/14/2026"}, "draw date"),
    ("pick3day", {"date": "2026-02-30"}, "draw date"),
])
def test_a_value_that_isnt_exactly_right_leaves_that_game_out(alias, change, why):
    reading = draws.read_api(_api(lambda e: _entry(e, alias)["latestDrawing"].update(change)))
    assert not reading.complete and len(reading.draws) == 15
    assert len(reading.problems) == 1 and why in reading.problems[0]
    assert reading.problems[0].endswith("left out.")
    with pytest.raises(FeedError):
        draws.parse_api(_api(lambda e: _entry(e, alias)["latestDrawing"].update(change)))


def test_a_next_draw_date_that_doesnt_fit_is_left_out_but_the_numbers_kept():
    def far(e):
        _entry(e, "cash5")["latestDrawing"]["jackpot"]["nextJackpotDate"] = "2027-01-30"
    reading = draws.read_api(_api(far))
    cash5 = next(d for d in reading.draws if d.game_id == "8")
    assert cash5.jackpot_date is None and cash5.numbers and not reading.complete
    assert "isn't within a week" in reading.problems[0]


def test_a_next_draw_date_on_the_draw_day_is_not_news():
    def same(e):
        _entry(e, "cash5")["latestDrawing"]["jackpot"]["nextJackpotDate"] = "2026-12-13"
    reading = draws.read_api(_api(same))
    assert reading.complete and reading.problems == []
    assert next(d for d in reading.draws if d.game_id == "8").jackpot_date is None


def test_a_new_extra_ball_label_is_kept_and_noted():
    def life(e):
        _entry(e, "millionaireforlife")["game"]["bonus"]["abbreviation"] = "Life Ball"
    reading = draws.read_api(_api(life))
    assert reading.complete and len(reading.draws) == 16
    assert next(d for d in reading.draws if d.game_id == "37").extra("Life Ball") == "05"
    assert reading.problems == ["Millionaire for Life: a new kind of extra ball, Life Ball. "
                                "It's shown as “Life Ball” until it's given a name."]


def test_a_game_pa_adds_goes_by_its_name_and_a_game_pa_closes_is_dropped():
    def change(e):
        new = _json.loads(_json.dumps(_entry(e, "cash5")))
        new["game"].update(alias="cash7", displayName="Cash 7")
        e.append(new)
        _entry(e, "match6")["game"]["closed"] = True
    reading = draws.read_api(_api(change))
    ids = [d.game_id for d in reading.draws]
    assert "cash7" in ids and "11" not in ids and reading.complete
    assert next(d for d in reading.draws if d.game_id == "cash7").title == "Cash 7"


def test_a_game_listed_twice_is_left_out():
    reading = draws.read_api(_api(lambda e: e.append(_json.loads(_json.dumps(_entry(e, "cash5"))))))
    assert "8" not in [d.game_id for d in reading.draws] and not reading.complete


@pytest.mark.parametrize("body,said", [
    (b"<html><body>We'll be right back</body></html>", "starts with <html>"),
    (b'{"games": []}', "isn't a list of games"),
    (b"[]", "no games"),
    (b"", "starts with"),
])
def test_something_that_isnt_the_data_is_refused_whole(body, said):
    with pytest.raises(FeedError, match=said):
        draws.read_api(body)


@pytest.mark.parametrize("change", [
    lambda e: _entry(e, "powerball")["game"]["bonus"].update(min=None),       # no lower bound
    lambda e: _entry(e, "powerball")["game"].update(mainNumbers=None),
    lambda e: _entry(e, "powerball")["game"].update(jackpot="fullJackpot"),
    lambda e: _entry(e, "powerball")["latestDrawing"].update(jackpot="$29,000,000"),
    lambda e: _entry(e, "powerball")["game"]["multiplier"].update(options="2,3,4,5,10"),
    lambda e: _entry(e, "powerball").update(game={"alias": ["powerball"]}),
])
def test_an_odd_value_never_stops_the_reading_of_the_other_games(change):
    reading = draws.read_api(_api(change))
    assert len(reading.draws) >= 15 and "8" in [d.game_id for d in reading.draws]


def test_a_bonus_ball_with_no_lower_bound_is_still_checked_against_its_upper_one():
    def no_min(e):
        _entry(e, "powerball")["game"]["bonus"]["min"] = None
    assert draws.read_api(_api(no_min)).complete
    def no_min_too_high(e):
        no_min(e)
        _entry(e, "powerball")["latestDrawing"]["bonus"] = 27
    reading = draws.read_api(_api(no_min_too_high))
    assert "12" not in [d.game_id for d in reading.draws] and not reading.complete


def test_an_empty_next_draw_date_is_no_next_date_as_in_the_feed():
    def empty(e):
        _entry(e, "cash5")["latestDrawing"]["jackpot"]["nextJackpotDate"] = ""
    reading = draws.read_api(_api(empty))
    assert reading.complete and reading.problems == []
    assert next(d for d in reading.draws if d.game_id == "8").jackpot_date is None


def test_a_new_game_with_a_long_name_still_fits_the_database():
    def add(e):
        for alias in ("powerballdoubleplayplus", "powerballdoubleplaybonus"):
            new = _json.loads(_json.dumps(_entry(e, "cash5")))
            new["game"].update(alias=alias, displayName=alias)
            e.append(new)
    ids = [d.game_id for d in draws.read_api(_api(add)).draws]
    long_ids = [i for i in ids if i.startswith("powerballdo")]
    assert len(long_ids) == 2 and len(set(long_ids)) == 2 and all(len(i) <= 16 for i in long_ids)


def test_double_plays_top_prize_is_its_cash_value_whether_or_not_pa_sends_it_that_day():
    # Dec 14 PA sent the drawing's value ($10,000,000); Dec 15 it left it empty
    # and the amount was only in the prize table. Either way: the cash value.
    def no_value(e):
        _entry(e, "powerballdoubleplay")["latestDrawing"]["jackpot"]["value"] = None
    for body in (API_DEC14, _api(no_value)):
        dp = next(d for d in draws.read_api(body).draws if d.game_id == "36")
        assert (dp.jackpot_text, dp.cash_value_text) == (None, "$10,000,000")
    mfl = next(d for d in draws.read_api(API_DEC14).draws if d.game_id == "37")
    assert (mfl.jackpot_text, mfl.cash_value_text) == ("$1,000,000 A Year For Life", None)
