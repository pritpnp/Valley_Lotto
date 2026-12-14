# Valley Lotto 🎟️

A watchdog for **PA Lottery scratch-off** tickets, built for a retailer who wants
to stop losing money on dead inventory. Once a day it checks the official PA
Lottery lists and tells you when:

1. **A game ended** — sales stopped. If it's a game **you carry**, that's a
   red-alert: pull the dead stock and note the winner-redemption deadline.
2. **A game's prizes are too low** — the good prizes are mostly claimed, so it's
   time to swap that old game for a fresh one.
3. **A game you carry quietly disappeared** from the active list (usually means
   it ended).

It reads PA's own scratch-off data, the same its website's pages are drawn
from (JSON at `https://www.palottery.pa.gov/api/v1/scratch-offs`). Until PA's
new site of Dec 14 2026 these were the "print" pages (`Print-Scratch-Offs.aspx`),
which answer 404 now.

| PA's list | What it gives us |
|-----------|------------------|
| `/games` | the authoritative list of games still on sale |
| `/games/prizes-remaining` | top-six prize values + **wins remaining** per game |
| `/games/sales-ended` | games whose sales have stopped (with their prize counts too) |
| `/games/{number}` (per game) | overall odds + the game's PA Bulletin notice (every prize printed), fetched once and cached |

Each list comes 50 games a page; every page is read. A list that has moved (a
404) fails the run loudly rather than warning quietly, and an answer that isn't
PA's data fails it too: only a site that's down or slow is retried next run.

### Rule #1: the active list decides alive vs. dead

A game is **alive only if it's on PA's list of games on sale** (`/games`). If
it's not there, it's dead — full stop — regardless of what any other list shows.
That check runs first.

### Data collected (twice a day, 30-day history)

The tracker scrapes **twice daily** (~12am & 12pm Eastern). Storage is
change-aware:

- **`data/scrape_log.jsonl`** — every scrape is recorded here (timestamp + content
  hash). Append-only; **never deleted** — the full archive of when we checked.
- **`data/snapshots/<ts>.json`** (parsed) and **`data/raw/<ts>/*.html.gz`** (raw
  HTML) — saved **only when the data actually changed** since the last scrape
  (even by one number). Identical scrapes are archived in the log without
  duplicating the data, and anything that *did* change is **kept** (not pruned).

Every report shows **all published prize tiers** per game with the **change since
the last scrape** and bottom-to-top weights (cheapest prize heaviest), so the
trend builds up over time and can train better swap logic later.

### How a game's quality is judged

- **Win odds (1:X) — the number that matters.** PA's published overall odds of
  winning **any** prize. Because the cheap break-even prizes vastly outnumber the
  jackpots, this is effectively a **low-prize-weighted** figure — exactly the
  "can a customer still win something?" signal. Lower is better; it stays about
  constant over a game's life. Games worse than your cutoff (default **1:4.5**)
  are flagged **🔻 WEAK ODDS** (poor to stock).
- **Prizes left (est.)** — how much of the *whole* game is unsold, estimated from
  the top-prize depletion. This works because prizes are shuffled evenly through
  the print run, so the top-prize % is a fair estimate of how much of the entire
  pack (cheap prizes included) is still out there — not just the jackpot. Below
  **40%** it's flagged **🟠 SWAP** (mostly sold through).
- **Lower prizes left** — the raw count of non-jackpot wins still in the pack, so
  you can see the low-prize availability directly.

> **Why not one "low-prize-weighted health %"?** Mathematically, on any single
> day a tier-weighted average of "% remaining" is *identical* to the top-prize %
> (every tier has the same fraction left at one moment, so the weights cancel).
> PA also doesn't publish original counts for the lower tiers. So a separate
> single-day low-prize % would just be the top-prize number in disguise — we don't
> fake one. The win odds **is** your low-prize signal, and the lower-prize counts
> show availability directly. (Detecting whether cheap prizes drain *faster* than
> the rest needs many days of history and is only weakly supported by PA's data.)

---

## 1. The only file you edit: `config.yaml`

```yaml
inventory:          # the games you carry, by PA game number
  - "5432"
  - "5310"

thresholds:
  top_prize_pct: 0.25        # "low" = under 25% of TOP prizes still unclaimed
  top_prize_count_floor: 1   # ...or 1-or-fewer top prizes left
  total_prize_pct: null      # optional rule on all prize tiers (e.g. 0.20)

report_all_games: false      # true = also scout EVERY game for low prizes
```

The **game number** is the 3–5 digit "Game #" printed on every PA scratch-off
page. Not sure of a number? Run the tracker once and open `reports/latest.md` —
every game it found is listed.

## 2. Run it

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m lottery_tracker
```

Each run:
- prints a report and writes it to `reports/latest.md` (+ a dated copy),
- saves a snapshot to `data/state.json` (+ dated history) so the **next** run can
  detect what *changed*,
- writes `reports/alerts.json` (used by the GitHub Action), and
- exits `2` if there's a critical alert (a game you carry ended) — handy for CI.

> Alerts only fire on **changes**. You won't be re-pinged every day about the
> same game — only when something newly ends or newly crosses your threshold.

## 3. Automate it (recommended)

`.github/workflows/track.yml` runs the tracker **daily** on GitHub Actions,
commits the new snapshot, and **opens a GitHub Issue** whenever there's a new
alert. No servers, no setup beyond editing `config.yaml`. You can also trigger it
manually from the repo's **Actions** tab ("Run workflow").

### Optional: email alerts

The Action already wires up email — it switches on the moment you add these repo
**Settings → Secrets and variables → Actions** secrets:

| Secret | Example | Notes |
|--------|---------|-------|
| `SMTP_HOST` | `smtp.gmail.com` | |
| `SMTP_PORT` | `587` | |
| `SMTP_USER` | `you@gmail.com` | |
| `SMTP_PASS` | *app password* | For Gmail, create a Google **App Password**, not your login password |
| `ALERT_TO` | `you@gmail.com` | comma-separated for multiple recipients |

To test email locally, set those as environment variables and run the tracker.

## If PA changes its page layout

The parser is verified against PA's live pages. If PA ever renames a column,
you'll get a clear `ParseError` listing the headers it actually saw. Fixes are
usually a one-liner — add the new wording to `_SYNONYMS` (Active/Sales-Ended) or
the column lists in `parse_remaining`/`parse_detail` in
[`src/lottery_tracker/parse.py`](src/lottery_tracker/parse.py). Capture the live
HTML to inspect with `PYTHONPATH=src python -m lottery_tracker --save-html`, then
re-run offline against it with `--offline`.

## How it's organized

```
config.yaml                     # your games + thresholds  (the file you edit)
src/lottery_tracker/
  fetch.py    # download the 3 PA pages (browser UA; the pages 403 otherwise)
  parse.py    # HTML tables -> Game records, mapped by header name
  model.py    # the Game data model + merge of the 3 pages
  state.py    # save/load snapshots so we can diff runs
  rules.py    # the alert logic (ended / low-prizes / removed)
  notify.py   # Markdown report, alerts.json, optional email
  cli.py      # ties it together: fetch -> parse -> diff -> alert -> report
src/lottery_app/                # multi-store web app (see docs/APP.md)
  db.py       # SQLite: stores, users (scrypt-hashed), per-store inventory
  auth.py     # password hashing/verification (stdlib scrypt)
  pa_data.py  # reads the shared state.json catalog into per-store dashboard rows
  main.py     # FastAPI routes: login, dashboard, inventory, store/user admin
  seed.py     # create the first store + admin login
.github/workflows/track.yml     # daily schedule + auto-issue
tests/                          # offline tests with HTML fixtures
```

## Multi-store web app

Each store gets its own login, staff, and inventory while sharing one PA
database. Quick start:

```bash
pip install -r requirements.txt -r requirements-app.txt
PYTHONPATH=src python -m lottery_app.seed --store "Main St" --username owner --role admin --import-config
export LOTTO_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')"
PYTHONPATH=src uvicorn lottery_app.main:app --port 8000
```

Full guide (roles, Docker, Cloudflare Tunnel on a Beelink): **[docs/APP.md](docs/APP.md)**.

## Tests

```bash
pip install pytest
PYTHONPATH=src python -m pytest -q
```

The tests run fully offline against HTML fixtures in `tests/fixtures/`, so the
parsing and alert logic are verified without touching the network.
