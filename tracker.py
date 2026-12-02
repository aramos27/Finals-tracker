"""THE FINALS -> Notion tracker.

Runs on GitHub Actions every ~10 minutes. Each run:
  1. downloads the current ranked leaderboard (community API, top 10,000)
  2. finds the player and the #500 entry (the last Ruby spot)
  3. compares the player's score with the last row in the Notion "Matches"
     database and logs a match if it changed
  4. saves a Ruby cutoff snapshot about once an hour
  5. overwrites today's row in "Daily" (end-of-day position once the day ends)
  6. rewrites the header and stat cards at the top of the Notion page

Only uses the Python standard library, so there is nothing to install.
Needs one secret: NOTION_TOKEN. Everything else lives in config.json.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API_BASE = "https://api.the-finals-leaderboard.com/v1/leaderboard"
NOTION_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"
USER_AGENT = "finals-notion-tracker (GitHub Actions, personal use)"


# ---------------------------------------------------------------- HTTP helpers

def http_json(method, url, headers=None, body=None):
    """Send a request and return (status, parsed JSON or None)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"error": raw.decode(errors="replace")[:500]}


class Notion:
    def __init__(self, token):
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
        }

    def call(self, method, path, body=None):
        status, data = http_json(method, NOTION_BASE + path, self.headers, body)
        if status >= 300:
            raise RuntimeError(f"Notion {method} {path} failed ({status}): {data}")
        return data

    def query(self, data_source_id, body):
        return self.call("POST", f"/data_sources/{data_source_id}/query", body)

    def query_all(self, data_source_id, body):
        results, cursor = [], None
        while True:
            page_body = dict(body, page_size=100)
            if cursor:
                page_body["start_cursor"] = cursor
            data = self.query(data_source_id, page_body)
            results.extend(data["results"])
            if not data.get("has_more"):
                return results
            cursor = data["next_cursor"]

    def create_row(self, data_source_id, properties):
        return self.call("POST", "/pages", {
            "parent": {"type": "data_source_id", "data_source_id": data_source_id},
            "properties": properties,
        })

    def update_row(self, page_id, properties):
        return self.call("PATCH", f"/pages/{page_id}", {"properties": properties})

    def children(self, block_id):
        return self.call("GET", f"/blocks/{block_id}/children?page_size=100")["results"]

    def summary_blocks(self, page_id):
        """Return (header callout, [stat card callouts]).

        The header is the first callout on the page. The cards are the first
        callout in each column of the first column row on the page."""
        header, cards = None, []
        for block in self.children(page_id):
            if block["type"] == "callout" and header is None:
                header = block
            elif block["type"] == "column_list" and not cards:
                for column in self.children(block["id"]):
                    found = next((b for b in self.children(column["id"]) if b["type"] == "callout"), None)
                    if found:
                        cards.append(found)
        return header, cards

    def update_callout(self, block_id, rich_text, icon_url=None):
        callout = {"rich_text": rich_text}
        if icon_url:
            callout["icon"] = {"type": "external", "external": {"url": icon_url}}
        self.call("PATCH", f"/blocks/{block_id}", {"callout": callout})


# ------------------------------------------------------- Notion property helpers

def p_title(text):
    return {"title": [{"text": {"content": text}}]}


def p_text(text):
    return {"rich_text": [{"text": {"content": text}}]}


def p_num(value):
    return {"number": value}


def p_select(name):
    return {"select": {"name": name}}


def p_date(dt):
    return {"date": {"start": dt.isoformat()}}


def get_num(row, name):
    return row["properties"][name]["number"]


def get_date(row, name):
    d = row["properties"][name]["date"]
    return datetime.fromisoformat(d["start"]) if d else None


def get_select(row, name):
    s = row["properties"][name]["select"]
    return s["name"] if s else None


# ----------------------------------------------------------------- Leaderboard

def fetch_leaderboard(season, platform):
    url = f"{API_BASE}/{season}/{platform}"
    status, data = http_json("GET", url)
    if status == 200 and data and data.get("data"):
        return data["data"]
    return None


def season_number(season):
    digits = "".join(c for c in season if c.isdigit())
    return int(digits) if digits else None


def load_current_season(configured, platform):
    """Use the newest season that has data: checks the next two season IDs
    first so a new season is picked up without editing config.json."""
    n = season_number(configured)
    if n is not None:
        for candidate in (f"s{n + 2}", f"s{n + 1}"):
            board = fetch_leaderboard(candidate, platform)
            if board:
                return candidate, board
    board = fetch_leaderboard(configured, platform)
    if not board:
        raise RuntimeError(f"Could not load leaderboard '{configured}' ({platform}).")
    return configured, board


def find_player(board, player):
    target = player.lower()
    for entry in board:
        if str(entry.get("name", "")).lower() == target:
            return entry
    return None


def ruby_cutoff(board):
    for entry in board:
        if entry.get("rank") == 500:
            return entry.get("rankScore")
    ranked = sorted(board, key=lambda e: e.get("rank", 10**9))
    return ranked[499].get("rankScore") if len(ranked) >= 500 else None


# ----------------------------------------------------------------- Summary box

def fmt(n):
    return f"{n:,}" if isinstance(n, (int, float)) else "–"


LEAGUE_IMAGES = ("https://raw.githubusercontent.com/leonlarsson/"
                 "the-finals-leaderboard/main/public/images/leagues/")
RUBY_IMAGE = LEAGUE_IMAGES + "ruby.png"


def league_image(league):
    """'Diamond 2' -> .../diamond-2.png, 'Ruby' -> .../ruby.png"""
    if not league:
        return None
    return LEAGUE_IMAGES + league.strip().lower().replace(" ", "-") + ".png"


def card(big, small):
    """A stat card: a bold value on the first line, a gray caption below."""
    return [
        {"text": {"content": big}, "annotations": {"bold": True}},
        {"text": {"content": "\n" + small}, "annotations": {"color": "gray"}},
    ]


def match_stats(matches):
    real = [m for m in matches if get_select(m, "Result") in ("Win", "Loss")]
    wins = sum(1 for m in real if get_select(m, "Result") == "Win")
    avg = sum(get_num(m, "Change") or 0 for m in real) / len(real) if real else 0
    return len(real), wins, len(real) - wins, avg


def build_header(cfg, season, now):
    tz = ZoneInfo(cfg["timezone"])
    return [
        {"text": {"content": cfg["player"]}, "annotations": {"bold": True}},
        {"text": {"content": f"  ·  Season {season_number(season) or season}  ·  "}},
        {"text": {"content": "Updated " + now.astimezone(tz).strftime("%d %b, %H:%M")},
         "annotations": {"color": "gray"}},
    ]


def build_cards(me, cutoff, matches):
    if me:
        change = me.get("change") or 0
        trend = f"▲{change}" if change > 0 else f"▼{abs(change)}" if change < 0 else "±0"
        rank_card = card(f"#{fmt(me['rank'])}", f"Rank  ·  24h {trend}")
        score_card = card(f"{fmt(me['rankScore'])} RS", me.get("league", ""))
    else:
        rank_card = card("Unranked", "Not in the top 10,000")
        score_card = card("– RS", "Back on the board to track")

    if cutoff is None:
        ruby_card = card("–", "Ruby cutoff unavailable")
    elif me and me["rankScore"] >= cutoff:
        ruby_card = card("In Ruby 💎", f"{fmt(me['rankScore'] - cutoff)} RS above #500")
    elif me:
        ruby_card = card(f"{fmt(cutoff - me['rankScore'])} RS to Ruby", f"Cutoff #500: {fmt(cutoff)} RS")
    else:
        ruby_card = card(f"{fmt(cutoff)} RS", "Ruby cutoff (#500)")

    count, wins, losses, avg = match_stats(matches)
    word = "match" if count == 1 else "matches"
    match_card = card(f"{count} {word}",
                      f"{wins}W {losses}L  ·  avg {avg:+.0f} RS" if count else "0W 0L  ·  this season")
    league_icon = league_image(me.get("league")) if me else None
    # (rich text, icon URL or None to keep the current icon) per card
    return [(rank_card, None), (score_card, league_icon), (ruby_card, RUBY_IMAGE), (match_card, None)]


def build_summary(cfg, season, me, cutoff, matches, now):
    """Single-box summary, used only if the page has no stat cards."""
    tz = ZoneInfo(cfg["timezone"])
    lines = []

    def line(label, value):
        lines.append({"text": {"content": label}, "annotations": {"bold": True}})
        lines.append({"text": {"content": value + "\n"}})

    line(f"{cfg['player']}", f"  ·  Season {season_number(season) or season}")
    if me:
        change = me.get("change") or 0
        arrow = f"+{change}" if change > 0 else str(change)
        line("Rank: ", f"#{fmt(me['rank'])}  ·  {me.get('league', '?')}  ·  "
                       f"{fmt(me['rankScore'])} RS  ·  24h: {arrow} places")
    else:
        line("Rank: ", "not in the top 10,000 right now")

    if cutoff is not None:
        if me and me["rankScore"] >= cutoff:
            gap = f"you're in Ruby ({fmt(me['rankScore'] - cutoff)} RS above #500)"
        elif me:
            gap = f"{fmt(cutoff - me['rankScore'])} RS to go"
        else:
            gap = "–"
        line("Ruby cutoff (#500): ", f"{fmt(cutoff)} RS  →  {gap}")

    real = [m for m in matches if get_select(m, "Result") in ("Win", "Loss")]
    wins = sum(1 for m in real if get_select(m, "Result") == "Win")
    losses = len(real) - wins
    if real:
        avg = sum(get_num(m, "Change") or 0 for m in real) / len(real)
        line("This season (tracked): ",
             f"{len(real)} matches  ·  {wins}W {losses}L  ·  avg {avg:+.0f} RS per match")
    else:
        line("This season (tracked): ", "no matches detected yet")

    lines.append({"text": {"content": "Updated " + now.astimezone(tz).strftime("%d %b %Y, %H:%M")},
                  "annotations": {"italic": True, "color": "gray"}})
    return lines


# ------------------------------------------------------------------------ Main

def run(cfg, notion, now=None):
    now = now or datetime.now(timezone.utc)
    season, board = load_current_season(cfg["season"], cfg["platform"])
    me = find_player(board, cfg["player"])
    cutoff = ruby_cutoff(board)
    print(f"Season {season}: {len(board)} entries, Ruby cutoff {cutoff}, "
          f"player {'found' if me else 'NOT found'}"
          + (f" (rank {me['rank']}, {me['rankScore']} RS)" if me else ""))

    matches_ds = cfg["matches_data_source_id"]
    season_filter = {"property": "Season", "select": {"equals": season}}

    # 1. Matches: compare with the last saved score for this season
    if me:
        last = notion.query(matches_ds, {
            "filter": season_filter,
            "sorts": [{"property": "Time", "direction": "descending"}],
            "page_size": 1,
        })["results"]
        score = me["rankScore"]
        common = {
            "Time": p_date(now),
            "Score after": p_num(score),
            "Rank": p_num(me["rank"]),
            "League": p_text(me.get("league", "")),
            "Season": p_select(season),
        }
        if not last:
            notion.create_row(matches_ds, {
                **common, "Match": p_title("Tracking started"), "Result": p_select("Start"),
                "Change": p_num(0),
            })
            print("No earlier rows for this season: saved the starting score.")
        else:
            before = get_num(last[0], "Score after")
            if before is not None and score != before:
                diff = score - before
                result = "Win" if diff > 0 else "Loss"
                notion.create_row(matches_ds, {
                    **common, "Match": p_title(f"{result} {diff:+,} RS"),
                    "Result": p_select(result), "Change": p_num(diff),
                    "Score before": p_num(before),
                })
                print(f"Match detected: {before} -> {score} ({diff:+})")
            else:
                print("No score change since the last check.")

    # 2. Ruby cutoff snapshot, about once an hour
    ruby_ds = cfg["ruby_data_source_id"]
    last_snap = notion.query(ruby_ds, {
        "sorts": [{"property": "Time", "direction": "descending"}], "page_size": 1,
    })["results"]
    last_time = get_date(last_snap[0], "Time") if last_snap else None
    if cutoff is not None and (
        last_time is None or now - last_time >= timedelta(minutes=cfg["ruby_snapshot_minutes"])
    ):
        tz = ZoneInfo(cfg["timezone"])
        props = {
            "Snapshot": p_title(now.astimezone(tz).strftime("%d %b %H:%M")),
            "Time": p_date(now), "Cutoff": p_num(cutoff), "Season": p_select(season),
        }
        if me:
            props.update({"My score": p_num(me["rankScore"]),
                          "Gap": p_num(cutoff - me["rankScore"]),
                          "My rank": p_num(me["rank"])})
        notion.create_row(ruby_ds, props)
        print("Saved a Ruby cutoff snapshot.")

    # 3. Daily row: today's row is overwritten on every run, so once the day
    #    is over it keeps the last value written (the end-of-day position).
    daily_ds = cfg.get("daily_data_source_id")
    if daily_ds:
        tz = ZoneInfo(cfg["timezone"])
        today = now.astimezone(tz).date()
        existing = notion.query(daily_ds, {
            "filter": {"property": "Date", "date": {"equals": today.isoformat()}},
            "page_size": 1,
        })["results"]
        props = {"Last update": p_date(now), "Season": p_select(season)}
        if cutoff is not None:
            props["Cutoff"] = p_num(cutoff)
        if me:
            props.update({"Rank": p_num(me["rank"]), "Score": p_num(me["rankScore"]),
                          "League": p_text(me.get("league", ""))})
        if existing:
            notion.update_row(existing[0]["id"], props)
        else:
            notion.create_row(daily_ds, {
                **props, "Day": p_title(today.strftime("%a %d %b")),
                "Date": {"date": {"start": today.isoformat()}},
            })
        print(f"Daily row for {today} updated.")

    # 4. Header and stat cards
    season_matches = notion.query_all(matches_ds, {"filter": season_filter})
    header, cards = notion.summary_blocks(cfg["notion_page_id"])
    if header and len(cards) >= 4:
        notion.update_callout(header["id"], build_header(cfg, season, now))
        for block, (text, icon) in zip(cards, build_cards(me, cutoff, season_matches)):
            notion.update_callout(block["id"], text, icon)
        print("Header and stat cards updated.")
    elif header:
        notion.update_callout(header["id"], build_summary(cfg, season, me, cutoff, season_matches, now))
        print("Summary box updated (no stat cards found).")
    else:
        print("Warning: no callout found on the page; summary not updated.")


def main():
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        sys.exit("NOTION_TOKEN is not set. Add it as a repository secret.")
    cfg = json.loads((Path(__file__).parent / "config.json").read_text())
    run(cfg, Notion(token))


if __name__ == "__main__":
    main()
