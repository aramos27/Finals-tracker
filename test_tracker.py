"""Offline test: fake leaderboard + fake Notion, runs the tracker logic end to end."""
import copy
from datetime import datetime, timedelta, timezone

import tracker

CFG = {
    "player": "Panchowooo#5118", "season": "s12", "platform": "crossplay",
    "timezone": "Europe/Berlin", "notion_page_id": "page",
    "matches_data_source_id": "M", "ruby_data_source_id": "R", "daily_data_source_id": "D", "ruby_snapshot_minutes": 55,
}


def make_board(my_score, my_rank=1200):
    board = [{"rank": r, "name": f"P{r}#0001", "rankScore": 80000 - r * 50, "league": "Ruby" if r <= 500 else "Diamond 1", "change": 0}
             for r in range(1, 2001) if r != my_rank]
    board.append({"rank": my_rank, "name": "Panchowooo#5118", "rankScore": my_score, "league": "Diamond 2", "change": 14})
    return board


class FakeNotion:
    def __init__(self):
        self.rows = {"M": [], "R": [], "D": []}
        self.callout_text = None

    def _wrap(self, props):
        out = {}
        for k, v in props.items():
            if "title" in v:
                out[k] = {"title": v["title"]}
            elif "rich_text" in v:
                out[k] = v
            elif "number" in v:
                out[k] = v
            elif "select" in v:
                out[k] = v
            elif "date" in v:
                out[k] = v
        return {"properties": out}

    def query(self, ds, body):
        rows = self.rows[ds]
        f = body.get("filter")
        if f and "select" in f:
            rows = [r for r in rows if r["properties"][f["property"]]["select"]["name"] == f["select"]["equals"]]
        if f and "date" in f:
            rows = [r for r in rows if r["properties"][f["property"]]["date"]["start"] == f["date"]["equals"]]
        if "Time" in (rows[0]["properties"] if rows else {}):
            rows = sorted(rows, key=lambda r: r["properties"]["Time"]["date"]["start"], reverse=True)
        return {"results": rows[: body.get("page_size", 100)], "has_more": False}

    def query_all(self, ds, body):
        return self.query(ds, dict(body, page_size=10**6))["results"]

    def create_row(self, ds, props):
        row = self._wrap(copy.deepcopy(props))
        row["id"] = f"{ds}{len(self.rows[ds])}"
        self.rows[ds].append(row)

    def update_row(self, page_id, props):
        for rows in self.rows.values():
            for r in rows:
                if r.get("id") == page_id:
                    r["properties"].update(self._wrap(copy.deepcopy(props))["properties"])

    def summary_blocks(self, page_id):
        return {"id": "header"}, [{"id": f"card{i}"} for i in range(4)]

    def update_callout(self, block_id, rich_text, icon_url=None):
        self.icons = getattr(self, "icons", {})
        if icon_url:
            self.icons[block_id] = icon_url
        text = "".join(t["text"]["content"] for t in rich_text)
        self.blocks = getattr(self, "blocks", {})
        self.blocks[block_id] = text
        self.callout_text = " | ".join(self.blocks.get(k, "") for k in ["header", "card0", "card1", "card2", "card3"])


def test():
    notion = FakeNotion()
    boards = {}
    tracker.fetch_leaderboard = lambda season, platform: boards.get(season)
    t0 = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)

    boards["s12"] = make_board(45000)
    tracker.run(CFG, notion, now=t0)                       # baseline
    tracker.run(CFG, notion, now=t0 + timedelta(minutes=10))  # no change
    boards["s12"] = make_board(45350)
    tracker.run(CFG, notion, now=t0 + timedelta(minutes=20))  # win
    boards["s12"] = make_board(45100)
    tracker.run(CFG, notion, now=t0 + timedelta(minutes=70))  # loss + new hourly snapshot

    m = notion.rows["M"]
    results = [r["properties"]["Result"]["select"]["name"] for r in m]
    assert results == ["Start", "Win", "Loss"], results
    assert [r["properties"]["Change"]["number"] for r in m] == [0, 350, -250]
    assert len(notion.rows["R"]) == 2, len(notion.rows["R"])
    cutoff = 80000 - 500 * 50
    assert notion.rows["R"][0]["properties"]["Cutoff"]["number"] == cutoff
    assert notion.rows["R"][0]["properties"]["Gap"]["number"] == cutoff - 45000
    print("\n--- summary ---\n" + notion.callout_text)
    assert "2 matches" in notion.callout_text and "1W 1L" in notion.callout_text and "9,900 RS to Ruby" in notion.callout_text

    assert notion.icons["card1"].endswith("/diamond-2.png") and notion.icons["card2"].endswith("/ruby.png"), notion.icons
    # player drops out of the top 10,000
    boards["s12"] = [e for e in make_board(45100) if not e["name"].startswith("Pancho")]
    tracker.run(CFG, notion, now=t0 + timedelta(minutes=80))
    assert len(notion.rows["M"]) == 3 and "Not in the top 10,000" in notion.callout_text

    # new season appears -> picked up automatically with a fresh baseline
    boards["s13"] = make_board(10000)
    tracker.run(CFG, notion, now=t0 + timedelta(minutes=90))
    assert notion.rows["M"][-1]["properties"]["Season"]["select"]["name"] == "s13"
    assert notion.rows["M"][-1]["properties"]["Result"]["select"]["name"] == "Start"
    # Daily rows: live during the day, frozen after Berlin midnight
    daily = FakeNotion()
    boards["s13"] = make_board(10000, my_rank=900)
    tracker.run(CFG, daily, now=datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc))
    boards["s13"] = make_board(10000, my_rank=850)
    tracker.run(CFG, daily, now=datetime(2026, 12, 2, 22, 55, tzinfo=timezone.utc))  # 23:55 Berlin
    boards["s13"] = make_board(10000, my_rank=870)
    tracker.run(CFG, daily, now=datetime(2026, 12, 2, 23, 5, tzinfo=timezone.utc))   # 00:05 Berlin, next day
    days = {r["properties"]["Date"]["date"]["start"]: r["properties"]["Rank"]["number"] for r in daily.rows["D"]}
    assert days == {"2026-12-02": 850, "2026-12-03": 870}, days
    print("Daily rows:", days)
    print("\nAll tests passed.")


if __name__ == "__main__":
    test()
