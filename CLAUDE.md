# Soroban: agent guide

Soroban keeps one person's whole portfolio in one SQLite DB (`data/invest.db`), with a local page for them and
the `invest` CLI for agents. Read `invest brief` first: it is the current state, sized for a prompt.
`CLAUDE.local.md` (git-ignored), when present, holds the owner's own accounts and rules for agents.

## Accounts

Each account has a kind and a sync mode (`invest account`):

| Sync mode | Kind | How it updates |
|---|---|---|
| `flex` | tradeable | IBKR Flex statement sync, by hand only (`invest sync ibkr` or the page's button). One such account, id `ibkr` |
| `manual` | tradeable | share counts the owner types in (the Accounts page, or `invest snapshot <account> --file holdings.csv`); prices from Yahoo |
| `balance` | locked | a balance the owner enters (`invest balance`), such as a pension |

Count the locked accounts in net worth only. Concentration, leverage and trading questions use the
tradeable accounts.

## Commands

Run from this folder: `python -m invest ...` (`invest.cmd ...` on Windows). Every command takes `--json`.
**Every write by an agent passes `--actor agent:<name>`**; without it the change is recorded as the owner's.

| Need | Command |
|---|---|
| State in one read | `invest brief` |
| One name, everything | `invest ticker MSFT --json` |
| Value figures and a DCF run | `invest value MSFT [--growth1 0.1 --discount 0.09 ...]` (never saved) |
| Open items | `invest health` |
| Any question the commands miss | `invest sql "SELECT ..."` (read-only connection) |
| Note, assessment or alert | `invest note add MSFT --body "..." --kind assessment --source <url> --actor agent:x` |
| Thesis change | `invest propose thesis MSFT --body "why" --why "..." --risks "..." --trigger "..." --actor agent:x` |
| Sell trigger seen | `invest trigger flag <id> --note "evidence" --actor agent:x` |
| Review done (owner said so) | `invest review mark MSFT --fy 2025 --item 10k --actor agent:x` |
| Dated figure | `invest metric set MSFT revenue FY2025 280e9 --unit USD --source <url> --actor agent:x` |
| Watchlist | `invest watch add AMZN --reason "..." --revisit-if "..." --target 180 --actor agent:x` |
| Stock group | `invest groups set NVDA "Chips" --actor agent:x` |
| Data jobs | `invest prices`, `invest fx`, `invest events`, `invest etfs`, `invest edgar [--symbol X]`, `invest backup`, `invest export` |
| Money put in against equity now | `invest deposits [--account ibkr]` |
| Deposits older than the Flex window | `invest deposits import --file rows.json --source "<statement>" --actor agent:x` (rows: day, amount, currency, amount_usd; reruns skip stored rows) |
| History older than Flex | `invest statement import --file <annual statement or PortfolioAnalyst JSON> --actor agent:x` (reruns skip stored rows) |
| IBKR's maintenance figure | `invest margin set --maintenance N --positions N --day YYYY-MM-DD --actor agent:x` (from the portal's Balances page); `invest margin` shows it |
| Daily closes since listing | `invest history [--full]` (held names plus QQQ and SPY, the Performance page benchmarks) |
| Sector of every traded stock | `invest sectors --actor agent:x` (Yahoo, GICS names; a Canadian name falls back to its .TO or .V listing) |
| Owner setup | `invest account add`, `invest ibkr setup`, `invest setting`, `invest plan set`, `invest rule` (owner only) |
| Demo DB of a fictional investor | `invest demo [--offline] [--replace]` (writes `data/demo.db`; `--offline` draws seeded prices) |
| The page | `invest serve [--port 8846]`; `invest --db <file> <command>` points any command at another DB |
| Base currency | `invest setting base_currency GBP` (owner only; fetches its daily ECB history) or the Accounts page. Text output and the brief use it; `--json` keeps US dollars |

## Rules for agents

- **Theses, decisions, rules, balances, settings, accounts, the sell-off plan and saved valuations are the owner's.**
  The store refuses them from an agent (exit code 2). Propose a thesis change instead; the owner accepts or
  dismisses it on the ticker page.
- **One IBKR Flex fetch at most, and only when asked.** The sync refuses a fetch within `ibkr_min_hours` (6) of the
  last request, good or failed, because repeated requests lock the token out with error [1025]. Never pass
  `--force` unless the last fetch failed. Never print or save the Flex token: `sync_ibkr.read_token()` reads it on
  each run from the `IBKR_FLEX_TOKEN` environment variable, else from the `ibkr_token_command` setting's output.
- Every metric and note that states a fact names its source.
- `data/` is gitignored and never leaves the machine: it holds account data.
- Never edit `data/invest.db` by hand. Schema changes go in a new numbered file in `invest/migrations/`.

## Data source choices

- IBKR syncs through the Flex query in the `ibkr_query_id` setting: positions, trades, daily equity and cash
  flows for its window (365 days at most). `docs/ibkr-flex.md` lists the sections the query needs. History
  older than the window comes from annual Activity Statements and PortfolioAnalyst NAV files
  (`invest statement import`). Gain since inception is equity minus net deposits (`views.money_in`).
- Flex commission is in each trade's currency: multiply by `fx_to_usd`.
- The crash map (`invest/risk.py`) scales every maintenance rate so the total matches the figure IBKR's
  Balances page showed (`margin_calibration` setting), because IBKR asks more than 25% for a concentrated or
  OTC holding and shows only the total. The open items, the brief and the Stress page's even-fall slider use the
  same figure (`risk.maintenance_rate`), and the `maintenance_margin` rule only when none is saved. Betas are
  weekly over two years: Asian closes land a day late in daily data.
- Earnings and ex-dividend dates come from Yahoo's calendar (one request per name).
- ETF look-through uses each held fund's Yahoo top 10, enough for the concentration check.
- SEC EDGAR figures: 5 years of annual revenue, operating and net income, operating cash flow, capex,
  equity, cash and long-term debt. Diluted EPS and diluted share counts come only from the newest annual
  filing, because a stock split restates them. No quarterly figures. Names outside the SEC get none. The SEC
  contact is the `sec_user_agent` setting (`invest edgar --user-agent "name email"`); never print it.

## Layout

| Path | Job |
|---|---|
| `invest/store.py` | connection (WAL), migrations, settings, every write with its audit row in `changes` |
| `invest/actions.py` | the write rules: who may write what; accounts, settings, groups and the plan |
| `invest/portfolio.py` | current positions, holdings merged by symbol with look-through, snapshot, margin cushion |
| `invest/health.py` | the open-items list, review years, current thesis. A thesis max weight above the single-name cap is the owner's own limit for that name: the name is checked against it and left out of the sector check. A holding priced above the owner's saved intrinsic value is a low item |
| `invest/views.py` | ticker detail, journal, watchlist, activity, income, brief |
| `invest/flex.py`, `invest/sync_ibkr.py` | IBKR Flex fetch, parse and store |
| `invest/sync_live.py` | a stopgap while Flex fails: positions and trades read through another IBKR API and saved as JSON, stored as a `live` sync that the next Flex sync clears |
| `invest/fetch.py` | Yahoo prices, calendar and ETF top-10s; ECB FX for every currency in use |
| `invest/fx.py` | exchange rates: every `fx_rates` pair is `USDxxx` (units per US dollar), read with forward-fill; `_usd` columns are the internal pivot. `Converter` gives the base currency's rate on any day, `Money` prints US-dollar amounts as base-currency text. Series convert at each day's rate, point figures at today's, cost basis at today's (so a gain in a base other than USD is close, not exact); prices stay in their own currency |
| `invest/edgar.py` | SEC filing links and the yearly figures in `CONCEPTS`; the SEC contact is the `sec_user_agent` setting, never in code or output |
| `invest/value.py` | yearly table, price ratios (only when statements and price are both USD), growth rates, the 10-year DCF, implied growth, the margin of safety to the owner's saved value (`valuations` table) |
| `invest/risk.py` | crash map for one IBKR stock: drawdowns since listing, weekly betas, the call price, the deposit or sale that survives a fall; drawn by `static/js/pages/crash.js` on the Stress page |
| `invest/performance.py` | the account's own history from IBKR's TWR: daily NAV against money put in, falls of 10% or more with what was traded during each, worst days, yearly returns, Sharpe and the rest, QQQ and SPY on the same days and with the same deposits (`benchmarks`), profit and loss by stock, group and sector (`results`), and the Forecast replays (`simulate`); the Performance page |
| `invest/plan.py` | the sell-off plan in the `plan` setting: the core holding must always be able to repeat its worst day since listing without a margin call; when the room shrinks under that, the next holdings in the order are sold, then the core is trimmed. The Plan page (`static/js/pages/plan.js`, with its edit drawer), an open item at or near a sale, and a brief line |
| `invest/categories.py` | stock groups by what a company does (`stock_groups` table), with the GICS sector as the fallback; used by the Wins and losses tab |
| `invest/costs.py` | what IBKR charged and why: commission by kind and month, order sizes, options before and after costs, same-week orders, Fixed against Tiered (rates in `PRICING`, from IBKR's pricing pages), interest against putting money in; the Costs page |
| `invest/importers/ibkr_statement.py` | annual statement and PortfolioAnalyst NAV files into trades, interest and `nav_daily` |
| `invest/upkeep.py` | backups (14 daily, a weekly copy to the `backup_offsite_dir` setting) and the Excel export |
| `server.py`, `static/` | the page on 127.0.0.1:8846 (vanilla JS modules, no build step). `page_meta()` writes the accounts and the base currency into the page, and `to_base()` turns each GET answer's money into the base currency (`_usd` keys plus the paths in `MONEY_PATHS`); `money()` in `ui.js` prints it, `dollars()` the few figures that stay in USD. The page opens scoped to IBKR when a Flex account exists: `/api/overview` and `/api/health` take `?scope=ibkr` (the default) or `?scope=all`, and the sidebar's scope switch (`scope()` in `static/js/ui.js`) picks one per window. The CLI and `invest brief` always cover every account. Before the first good Flex sync, the Costs, Performance, projection and crash-map routes answer `{"no_flex": true}` and their pages show one line (`noFlex()` in `ui.js`) |
| `static/themes.css` | the Washi (default) and Banknote themes over the base tokens in `app.css`; the `ui_theme` setting picks one, and `server.py` writes it into the page |
| `tools/theme_art.py` | draws `static/themes/guilloche.svg`, the Banknote background |
| `Investments.pyw` | launcher: reuse a running server, else start one, open an app window in Chrome or Edge |
| `tools/daily.pyw` | the daily job for Windows Task Scheduler (`invest daily`: FX, prices, calendar, EDGAR, backup, never an IBKR sync) |
| `tools/shot.py` | headless screenshots of each page (`tools/shot.py ticker`, `costs@options` for one tab, `--theme banknote` for the other theme, `overview-all` for the all-accounts scope) into `INVEST_SHOTS`. Shoot `overview-all` in a run of its own: the page after it can catch the Overview again |
| `tools/clicks.py` | the click suite: one example of every kind of control on every page, drawer forms filled and saved, on a DB copy in `%TEMP%/invest-clicks` (replaced each run) with the IBKR sync and price refresh stubbed |

## Checks

- Fast, before each commit: `python -m pytest -q`, plus `tools/shot.py <page>` for a page you touched (it uses
  Playwright's Chromium or the installed Edge, serves on a free port and only reads).
- Slow, before a release or after a change to a page's click handlers: `tools/clicks.py` (all pages) or
  `tools/clicks.py reviews t/MSFT` (named pages). Exit 1 on a script error, a failed click or a script-error toast.
- Page layout: a page with more than one question splits into tabs (`tabs()` in `ui.js`, the last tab kept per page). Each tab
  opens with one answer sentence (`.lede`), and method notes fold into `how()`. Tables carry the detail, not paragraphs.
  Every `table.t` with a `<thead>` sorts by a click on a heading (`sortableTables()` in `ui.js`); add class `nosort` to a table whose row order
  means something, and `data-v` to a cell whose text does not sort right. The Watchlist page is out of the rail and the Ctrl+K list
  (`hidden` in `app.js`), but `#/watchlist` still opens it. Decision reasons that say "no reason recorded" are not shown.
- Page scripts never name a variable `window`, `document`, `location` or another browser global;
  a pytest test enforces it.
- The page's writes post JSON to `/api/*` and act as the owner. A POST with a foreign `Origin` is refused.
