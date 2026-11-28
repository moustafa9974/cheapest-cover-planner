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
app/streamlit_app.py      dashboard
scripts/refresh_data.py   daily data refresh
tests/                    11 tests (formulas, constraints, determinism, no-hindsight)
```

## Next steps

- Run `scripts/refresh_data.py` daily (Windows Task Scheduler) and send alerts when a choice flips.
- A WhatsApp/Telegram assistant: the AI understands the question, the optimizer gives the numbers.
- Add the EGP financing case and the soybean crush margin (meal + oil vs beans).
- Silo temperature sensors (ESP32) to cut spoilage.
