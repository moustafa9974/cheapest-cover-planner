# Cheapest Cover Planner

**Finds the cheapest way for an Egyptian grain importer to cover its corn and soybean needs,
using only prices that can be locked today.** No forecasts: same inputs, same answer.

Built with Cairo 3A's business in mind: import corn and soybeans in USD, process and sell in
EGP, and protect a thin margin.

## What it answers

| Question | Where |
|---|---|
| What should we lock today, from which origin, arriving which month? | **Plan** tab (optimizer) |
| What does one ton really cost us delivered to Egypt, and why? | **Landed cost** tab |
| Should we buy now and store, or lock the later month now? | **Buy now or lock?** tab |
| Would this rule have saved money in the past? | **Backtest** tab |
| What happens to our EGP cost if the pound moves? | FX scenarios on the **Plan** tab |
| What does the plan look like with the quotes we actually received? | **Supplier offers** tab |
| Should we crush imported beans or import meal and oil? | **Crush margin** tab |
| What changed since yesterday, and can I just ask? | **Alerts & assistant** tab, daily brief, Telegram bot |

## Run it

```powershell
cd C:\Users\moustafa\Desktop\stock
.venv\Scripts\python scripts\refresh_data.py      # download latest CBOT curve + USD/EGP
.venv\Scripts\streamlit run app\streamlit_app.py  # open the dashboard
.venv\Scripts\python -m pytest -q                 # run the tests
```

First-time setup on another PC: `python -m venv .venv` then
`.venv\Scripts\pip install -r requirements.txt`.

## How it works (all deterministic)

**1. Landed cost per ton** (`coverplanner/landed.py`)

```
FOB     = CBOT futures ($/t) + origin premium
CFR     = FOB + ocean freight
CIF     = CFR x (1 + insurance %)
Landed  = CIF + port & discharge + import duty % + bank/LC fee %
EGP/t   = Landed x USD/EGP
```

CBOT quotes are cents per bushel. $/t = cents x bushels-per-ton / 100
(corn 39.368 bu/t, soybeans 36.744 bu/t). A cargo arriving in month M is priced
off the first futures contract at or after M.

**2. Buy now or lock later** (cash-and-carry rule)

```
carry per ton-month = storage + landed x interest/12 + shrink
if (later price - today's price) > carry x months  -> buy now and store
else                                               -> lock the later month now
```

**3. Cheapest cover plan** (`coverplanner/optimizer.py`): a mixed-integer linear program
(PuLP + CBC solver) that chooses whole cargoes by commodity, origin and arrival month to
minimise total cost (purchases + storage/interest/shrink − value of leftover stock), while
respecting:

- monthly demand and safety stock,
- silo capacity when ships unload,
- a port limit on cargoes per month,
- origin shipping seasons (e.g. Brazil corn Jul–Jan, Black Sea corn Oct–May).

It is compared with two benchmarks:
- **Usual origin:** buy just-in-time, always from one origin.
- **Sharp buyer:** buy just-in-time from the cheapest origin each month. The gap to this
  benchmark is what the optimizer itself adds.

**4. Backtest** (`coverplanner/backtest.py`): every past Friday, for every later contract month
quoted that day, it compares "buy the nearby contract and store" with "lock the later contract",
using only that day's prices. Both are lockable on the day, so there is no hindsight.

**5. Supplier offers** (`coverplanner/offers.py`): download the Excel template from the
Supplier offers tab, fill one row per quote (commodity, origin, arrival month, premium, freight,
optional cargo limit, supplier, expiry), and upload it. Offers replace the placeholder for the
same commodity/origin/month; switch on "offered options only" to plan strictly from real quotes.
Bad rows are skipped with the reason (unknown commodity, expired offer, implausible numbers).
"Use for daily brief" saves them to `data/offers/latest.xlsx` for the morning run and the bot.
Offers are company data: `data/offers/` is git-ignored.

**6. Crush margin** (`coverplanner/crush.py`)

```
Board crush ($/t beans)  = meal futures x 0.733 + oil futures x 0.183 - bean futures
Plant margin ($/t beans) = meal import parity x meal yield + oil import parity x oil yield
                           - landed bean cost - processing cost
```

Import parity = what the same meal/oil would cost delivered to Egypt. Positive margin means
crushing imported beans beats importing the products. Meal (ZM) and oil (ZL) curves are live;
yields, processing cost and meal/oil premiums and freight are placeholders (editable in the tab).

**7. Daily brief and alerts** (`coverplanner/alerts.py`, `scripts/daily_run.py`): refreshes
prices, reruns everything, compares with yesterday's snapshot and lists only what changed:
cheapest origin switched, store-or-lock flipped, crush-or-import flipped, futures or USD/EGP
moved more than 2%. Sends to Telegram when configured, and always saves to `data/alerts/`.

**8. Assistant** (`coverplanner/assistant.py`, `scripts/telegram_bot.py`): ask in English or
Arabic, in the dashboard or on Telegram. With Claude credentials, Claude (Opus 5.5, low effort)
reads the question and calls six tools that run the same engine as the dashboard, so every
number in a reply comes from the engine, never from the model. Server-side refusal fallback is
enabled. Without credentials it answers keyword commands (plan, cost corn March, store
soybeans, crush, market, backtest).

## Deploy for free (Streamlit Community Cloud + Gemini free tier)

Everything below costs nothing.

**1. Get a free Gemini key.** Go to aistudio.google.com, sign in, click "Get API key", create one.
The assistant uses `gemini-3.5-flash-lite` (free tier; change `assistant.gemini_model` in
`config/assumptions.json`, e.g. to `gemini-4-hydrogen`). Free-tier limits are per Google project
and reset daily; when they run out, the app answers with the engine's direct output instead.

**2. Deploy the dashboard.** Go to share.streamlit.io, sign in with GitHub, click "Create app":
- Repository: `moustafa9974/cheapest-cover-planner`, branch `main`
- Main file path: `app/streamlit_app.py`
- Advanced settings: Python **3.11**, and in **Secrets** paste:

```toml
GEMINI_API_KEY = "your-gemini-key"
```

Click Deploy. You get a public link (`https://<name>.streamlit.app`) to share.

**3. Free daily brief (optional).** In the GitHub repo: Settings > Secrets and variables >
Actions, add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. The workflow in
`.github/workflows/daily-brief.yml` runs Sunday-Thursday at 05:30 UTC, sends the brief to
Telegram, and commits refreshed prices, which makes the Streamlit app redeploy with them. Run it
by hand from the Actions tab to test.

**Privacy.** Google states that free-tier content is used to improve its products. So the app
never sends supplier names or quoted premiums/freight to Gemini, only engine results (landed
totals, plan, margins), and uploaded offers stay in the browser session. For confidential use,
switch to a paid key (Gemini paid tier or the Claude API), where content is not used for training.

**What Streamlit Cloud cannot do:** run the Telegram question bot (apps sleep when idle and
cannot run background jobs). The daily brief runs on GitHub Actions instead; the question bot
needs a machine that stays on (`scripts/telegram_bot.py`).

**Answer modes** (picked automatically): Claude if `ANTHROPIC_API_KEY` is set, else Gemini if
`GEMINI_API_KEY` is set, else keyword commands. With Gemini, every number in a reply is checked
against the engine's tool results; a reply with any unmatched number is replaced by the engine's
direct answer.

## Setting up alerts and the bot

```powershell
# 1. Telegram: create a bot with @BotFather, then set (current user, persists):
setx TELEGRAM_BOT_TOKEN "<token from BotFather>"
setx TELEGRAM_CHAT_ID "<your chat id>"
setx TELEGRAM_ALLOWED_CHAT_IDS "<comma-separated chat ids allowed to ask questions>"
# 2. Optional, for natural-language answers:
setx ANTHROPIC_API_KEY "<your Claude API key>"
# 3. Try it:
.venv\Scripts\python scripts\daily_run.py --dry-run
.venv\Scripts\python scripts\telegram_bot.py
# 4. Schedule the morning brief (weekdays 07:30):
schtasks /Create /TN "CoverPlannerBrief" /SC WEEKLY /D SUN,MON,TUE,WED,THU /ST 07:30 /TR "\"%CD%\.venv\Scripts\python.exe\" \"%CD%\scripts\daily_run.py\""
```

Only chats on the allow-list get answers; others are told their chat id so an admin can add
them deliberately. Keep tokens in environment variables, never in files.

## What the real data says today (Nov 2026)

- **Backtest, Oct 2024 → Nov 2026** (169 decision points): locking forward beat buying early
  and storing **every time**. The futures market paid on average only **36% (corn)** and
  **18% (soybeans)** of the full cost of storing. The habit of buying early and storing would
  have cost about **$18/t on corn and $31/t on soybeans**, roughly $0.9M and $1.6M per
  50,000 t cargo. This assumes 8%/yr financing, $2.5/t/month storage and 0.1%/month shrink.
- **Today's plan:** with the placeholder origin costs, origin choice drives most of the
  saving. Against a sharp buyer, the timing and stock planning adds only about $0.11/t this
  month, because the current curve barely pays for storage. That is an honest result, not a
  failure: the tool says "nothing to gain from timing right now".

## Honest limits (say these out loud)

1. **Origin premiums, freight and fees are placeholders** (`config/assumptions.json`, also
   editable in the Assumptions tab). Only CBOT futures and USD/EGP are live. With real
   supplier and broker quotes, the plan becomes real.
2. **USD/EGP is the one leg that is hard to lock in Egypt.** It is shown as scenarios, never
   predicted.
3. **Backtest coverage is partial.** Yahoo Finance has removed most expired contracts, so only
   the contract months it still serves give decision points. Origin premium, freight and FX
   are held fixed in the backtest. With the company's own purchase records it becomes exact.
4. Inventory financing in the optimizer uses an average price per commodity (keeps the model
   linear). Quality differences between origins are not modelled.
5. Prices are delayed exchange data, fine for planning, not for execution.

## What to ask Cairo 3A for

Monthly needs by product · usual origins and ports · real premium and freight quotes ·
silo capacity and storage cost · borrowing rate (USD and EGP) · past purchases (for an exact
backtest).

## Project layout

```
config/assumptions.json   all editable inputs (origins, costs, operations)
coverplanner/units.py     bushel conversion, CBOT contract months
coverplanner/data.py      download + cache prices (data/)
coverplanner/landed.py    landed cost, seasons, carry cost
coverplanner/optimizer.py MILP plan, benchmarks, explanations, carry rule
coverplanner/backtest.py  no-hindsight historical check
coverplanner/offers.py    supplier offer template, upload and validation
coverplanner/crush.py     soybean crush margin and board crush history
coverplanner/alerts.py    daily snapshot, change detection, morning message
coverplanner/notify.py    Telegram sending (standard library only)
coverplanner/assistant.py Claude / Gemini tool-use assistant + keyword fallback
app/streamlit_app.py      dashboard (8 tabs)
.github/workflows/        free daily brief on GitHub Actions
scripts/refresh_data.py   data refresh
scripts/daily_run.py      morning brief: refresh, compare, send
scripts/telegram_bot.py   Telegram question bot
tests/                    29 tests (formulas, constraints, determinism, no-hindsight,
                          offers, crush, alerts, Claude and Gemini tool loops on mocks)
```

## Next steps

- Coverage and exposure tracker: what is already bought, % covered, mark-to-market.
- What-if stress test and "why did our cost change" attribution.
- WhatsApp delivery (needs a Meta Business account; Telegram works today).
- Add the EGP financing case; port/demurrage constraints; feed formulation.
- Silo temperature sensors (ESP32) to cut spoilage.
