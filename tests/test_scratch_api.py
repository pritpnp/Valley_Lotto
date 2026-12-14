"""PA's scratch-offs from its new site's data (Dec 14 2026 on): read into the
same Games the old print pages gave, every page of each list fetched, and a
moved address failing loudly instead of warning at every run.

Uses a slice of PA's real data from Dec 14 2026 (tests/fixtures/pa/)."""

import json
from pathlib import Path

import pytest

from lottery_tracker import cli, fetch, parse
from lottery_tracker.model import Game, merge_games
from lottery_tracker.state import load_game_page

PA = Path(__file__).parent / "fixtures" / "pa"
LISTS = json.loads((PA / "scratch-offs_2026-12-14.json").read_text())
GAME_1807 = (PA / "scratch-off-game-1807_2026-12-14.json").read_text()


def read(view):
    return {g.game_number: g for g in parse.parse_api_list(json.dumps(LISTS[view]), view=view)}


def test_a_game_reads_as_the_print_pages_gave_it():
    g = read("remaining")["1807"]
    assert (g.name, g.price, g.status, g.source_pages) == ("Festive $5,000", 50.0, "active", ["remaining"])
    assert g.on_sale_date == "11/2026" and g.sales_end_date is None
    assert g.prize_tiers[:2] == [{"value": "$5,000", "remaining": 7621}, {"value": "$500", "remaining": 3108}]
    assert len(g.prize_tiers) == 6
    assert (g.top_prize_value, g.top_prizes_remaining) == ("$5,000", 7621)


def test_an_ended_game_has_its_end_of_sales_date_as_the_print_page_wrote_it():
    g = read("ended")["1792"]
    assert (g.name, g.status, g.source_pages) == ("Wild Side", "ended", ["sales_ended"])
    assert (g.on_sale_date, g.sales_end_date) == ("07/2026", "11/22/2026")


def test_each_prize_keeps_its_own_count():
    # Game 1693's top prize is a vehicle. The print page's reader took dollar
    # amounts only, so every count slid up a row ($5,000 got the vehicles' 6).
    tiers = read("remaining")["1693"].prize_tiers
    assert tiers[:2] == [{"value": "VEHICLE", "remaining": 6}, {"value": "$5,000", "remaining": 4}]


def test_pas_empty_placeholder_prizes_are_dropped():
    tiers = read("remaining")["1774"].prize_tiers
    assert len(tiers) == 5 and "0" not in [t["value"] for t in tiers]


def test_an_ended_game_off_the_prizes_list_takes_its_counts_from_the_ended_list():
    games = merge_games(list(read("remaining").values()), list(read("ended").values()),
                        list(read("active").values()))
    assert games["1704"].prize_tiers and games["1704"].status == "ended"
    # On both lists: the prizes-remaining list's counts are the ones kept.
    assert games["1792"].prize_tiers == read("remaining")["1792"].prize_tiers
    # The active list decides what's still selling: PA's new site has Wild Side ended.
    assert games["1792"].status == "ended" and games["1807"].status == "active"


@pytest.mark.parametrize("text", ["<html>We'll be right back</html>", '{"items": []}', ""])
def test_something_that_isnt_a_list_of_games_fails_loudly(text):
    with pytest.raises(parse.ParseError):
        parse.parse_api_list(text, view="active")


def test_an_entry_without_a_game_number_is_skipped():
    games = parse.parse_api_list(json.dumps([{"gameName": "x"}, {"gameNumber": "12"},
                                             LISTS["active"][0]]), view="active")
    assert [g.game_number for g in games] == [LISTS["active"][0]["gameNumber"]]


def test_one_game_gives_its_odds_and_its_bulletin_notice():
    info = parse.parse_game_page(GAME_1807)
    assert info["odds"] == "1:3.47"
    assert info["bulletin_url"].startswith("https://www.pacodeandbulletin.gov/")
    assert parse.parse_game_api('{"odds": "about 1 in 3", "rulesUrl": "https://elsewhere"}') == \
        {"top_prizes_original": None, "odds": None, "bulletin_url": None}


def test_every_page_of_a_list_is_fetched(monkeypatch):
    asked = []
    pages = {1: {"totalItems": 3, "page": 1, "pageSize": 2, "items": [{"gameNumber": "1"}, {"gameNumber": "2"}]},
             2: {"totalItems": 3, "page": 2, "pageSize": 2, "items": [{"gameNumber": "3"}]}}

    def fake(url, **kw):
        asked.append(url)
        return json.dumps(pages[int(url.split("page=")[1].split("&")[0])])
    monkeypatch.setattr(fetch, "fetch", fake)
    assert [i["gameNumber"] for i in json.loads(fetch.fetch_active())] == ["1", "2", "3"]
    assert asked == [fetch.ACTIVE_URL + "?page=1&pageSize=50", fetch.ACTIVE_URL + "?page=2&pageSize=50"]


def test_an_answer_that_isnt_pas_list_is_a_data_error_not_an_outage(monkeypatch):
    monkeypatch.setattr(fetch, "fetch", lambda url, **kw: "<html>Checking your browser</html>")
    with pytest.raises(fetch.DataError):
        fetch.fetch_remaining()


class Resp:
    def __init__(self, code):
        self.status_code, self.text = code, "<html>not here</html>"

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}", response=self)


def test_a_moved_address_is_not_retried_and_not_forgiven(monkeypatch, tmp_path):
    # What happened on Dec 14 2026: PA's new site answered 404 for the old pages,
    # and the tracker said "PA's website did not answer" and exited 75 (a
    # warning) at every run. A 404 is no outage: the run fails and says why.
    calls = []
    monkeypatch.setattr(fetch.requests, "get", lambda url, **kw: calls.append(url) or Resp(404))
    with pytest.raises(fetch.GoneError, match="404"):
        fetch.fetch("https://www.palottery.pa.gov/gone")
    assert len(calls) == 1
    with pytest.raises(fetch.GoneError):
        cli.run(["--config", "config.yaml", "--no-email"])


def test_a_new_game_is_looked_up_by_its_number_and_its_page_kept(monkeypatch, tmp_path):
    fetched = []
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path)
    monkeypatch.setattr(parse, "parse_bulletin", lambda h: {"prize_originals": {"5000.0": 10}})

    def fake(url):
        fetched.append(url)
        return GAME_1807 if url == fetch.GAME_URL.format(number="1807") else "<bulletin>"
    monkeypatch.setattr(cli.fetch, "fetch", fake)
    monkeypatch.setattr(__import__("time"), "sleep", lambda s: None)
    current = {"1807": Game(game_number="1807", price=50, status="active", top_prize_value="$5,000")}
    originals = {}
    cli._enrich_with_originals(current, {"1807"}, originals, offline=False, save_html=False)
    assert fetched[0] == "https://www.palottery.pa.gov/api/v1/scratch-offs/games/1807"
    assert fetched[1].startswith("https://www.pacodeandbulletin.gov/")
    assert originals["1807"]["odds"] == "1:3.47" and current["1807"].odds == "1:3.47"
    assert current["1807"].tier_originals == {"5000.0": 10}
    assert load_game_page(tmp_path / "pa_pages", "1807", "game", ext="json") == GAME_1807
