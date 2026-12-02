# THE FINALS → Notion tracker

Every ~10 minutes, GitHub Actions runs `tracker.py`. The script reads the ranked leaderboard (top 10,000, through the community API at api.the-finals-leaderboard.com) and updates your Notion page "THE FINALS Tracker" with:

- **Summary box**: rank, league, score, 24h change, Ruby cutoff and how far you are from it, and the number of matches tracked this season
- **Matches**: one row each time your score changes (estimated matches, win or loss, and the RS gained or lost)
- **Ruby cutoff**: one row per hour with the score of #500, your score and the gap

## Files

| File | What it does |
|---|---|
| `tracker.py` | The script. Uses only built-in Python, so there's nothing to install. |
| `config.json` | Your Embark ID, the season, and the Notion page and database IDs. Nothing secret is in here. |
| `.github/workflows/track.yml` | Tells GitHub when to run the script and how. |
| `test_tracker.py` | Offline test with fake data. Optional: `python test_tracker.py` |

## Setup (about 10 minutes)

### 1. Create a Notion integration (the script's key)
1. Go to <https://www.notion.so/profile/integrations> → **New integration**.
2. Name it something like "Finals tracker", pick your workspace, type **Internal**, then **Save**.
3. Copy the **Internal Integration Secret** (it starts with `ntn_`). Keep it private.
4. Open your **THE FINALS Tracker** page in Notion → **•••** (top right) → **Connections** → find your integration and confirm. Without this step, the script can't see the page.

### 2. Create the GitHub repo
1. On GitHub, go to **New repository**. Name it e.g. `finals-tracker` and choose **Public** (Actions minutes are free for public repos). Tick "Add a README", then **Create**.
2. **Add file → Upload files**, then drag in `tracker.py`, `config.json`, `test_tracker.py` and this `README.md`. Commit.
3. The workflow lives in a hidden folder, so create it by hand: **Add file → Create new file**. Type the name `.github/workflows/track.yml` (GitHub creates the folders as you type the `/`), paste in the contents of `track.yml`, then commit.

### 3. Add the secret
Repo → **Settings → Secrets and variables → Actions → New repository secret**
- Name: `NOTION_TOKEN`
- Value: the `ntn_...` key from step 1

### 4. Test it
Repo → **Actions** tab → **Track THE FINALS** → **Run workflow**. After about 30 seconds, open the run:
- Green tick: check Notion. The summary box should be filled in, there should be a "Tracking started" row in Matches, and the first Ruby cutoff row should be there.
- Red cross: open the "Update Notion" step and read the error. The most common one is "Could not find data source", which means step 1.4 (connecting the integration to the page) is missing.

The timer takes over from there. The first match shows up after your next ranked game.

## Good to know
- **Top 10,000 only.** If you're not on the leaderboard, the summary says so and the cutoff is still tracked. Tracking picks up again automatically when you're back on the list.
- **Matches are estimates.** Each score change counts as one match. Two games between checks count as one, and a game that doesn't change your score isn't counted.
- **New seasons** are detected automatically: the script checks for the next season ID on each run and starts a fresh baseline. You can update `"season"` in `config.json` when a season starts, but you don't have to.
- **Run times**: GitHub often starts scheduled runs a few minutes late and sometimes skips one. That's normal.
- **Pausing**: Actions → Track THE FINALS → **•••** → Disable workflow.
- **Don't rename** the Notion databases' columns, and keep the summary box as the first callout on the page.
