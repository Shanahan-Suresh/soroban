# Soroban

A soroban is a Japanese abacus. This one counts your money. More usefully, it counts your excuses.

Every account lives in one place, with the reason behind every buy written next to it. "Long-term
conviction" can't turn up later as a reason nobody wrote down. Under the hood it's one SQLite file, a page
served from your own machine, plus a command line for AI agents. Agents can add notes or flag things, but
they can't quietly rewrite your theses. Every write they make goes in the log under their name.

It tracks the boring homework too, like whether this year's annual report actually got read. It also holds
you to your own rules. Set a limit for one company, one sector or leverage. Cross it and you'll hear about
it. On margin? It works out how far each holding can fall before the broker comes calling, with the order
to sell in if it does.

Nothing leaves your machine except requests for public data (Yahoo Finance prices, ECB exchange rates, SEC
filings) and, if you connect it, your own IBKR Flex statement.

It has two skins. **Washi** is light, on Japanese paper patterns:

![Overview in the Washi skin](docs/screens/overview-washi.webp)

**Banknote** is dark, with guilloche lines:

![Plan in the Banknote skin](docs/screens/plan-banknote.webp)

| Washi | Banknote |
|---|---|
| ![Ticker, Washi](docs/screens/ticker-washi.webp) | ![Ticker, Banknote](docs/screens/ticker-banknote.webp) |
| ![Stress test, Washi](docs/screens/stress-washi.webp) | ![Stress test, Banknote](docs/screens/stress-banknote.webp) |
| ![Performance, Washi](docs/screens/performance-washi.webp) | ![Performance, Banknote](docs/screens/performance-banknote.webp) |
| ![Accounts, Washi](docs/screens/accounts-washi.webp) | ![Accounts, Banknote](docs/screens/accounts-banknote.webp) |

The screenshots show the demo investor: invented holdings, replayed on real public closes.

## Quick start

Python 3.12 or newer.

```
git clone https://github.com/Shanahan-Suresh/soroban.git
cd soroban
python -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip install -r requirements.txt
.venv/bin/python -m invest demo                    # builds data/demo.db from public prices
.venv/bin/python -m invest --db data/demo.db serve
```

Then open http://127.0.0.1:8846/. `invest demo --offline` builds the same kind of DB from seeded prices,
without the network.

For your own portfolio, leave out `--db`: `python -m invest serve` opens `data/invest.db`, which starts
empty with a welcome panel. On Windows, `Investments.pyw` starts the server (or reuses a running one) and
opens the page in a Chrome or Edge app window.

## Your accounts

Add accounts on the **Accounts & sync** page, or with `invest account add`. Each account has one of three
sync modes:

| Sync mode | For | How it updates |
|---|---|---|
| `manual` | any broker | share counts you type in on the Accounts page, or `invest snapshot <account> --file holdings.csv`. Prices come from Yahoo |
| `balance` | a pension or other locked money | a balance you enter when a statement arrives |
| `flex` | Interactive Brokers | a Flex statement sync, by hand only: positions, trades, daily equity, deposits, dividends and interest |

A holdings CSV has a header row: `symbol, quantity, price, currency, avg_cost, name`. Only symbol and
quantity are required, and each line can be in its own currency.

Locked accounts count in net worth only. Concentration, leverage and the stress test use the tradeable
accounts.

### Interactive Brokers

`docs/ibkr-flex.md` lists the sections and fields the Flex query needs. Then:

```
invest ibkr --query-id 123456
```

The token comes from the `IBKR_FLEX_TOKEN` environment variable, or from a command that prints it
(`invest ibkr --token-command "..."`, for a password manager or a secret store). Soroban never saves the
token. A sync fetches one statement (the last 365 days at most), and a guard allows one fetch in 6 hours,
because IBKR locks a token out after repeated requests. History older than the Flex window comes in through
`invest statement import` (annual Activity Statements and PortfolioAnalyst NAV files).

## Base currency

Every figure shows in one base currency, US dollars by default. Pick another on the Accounts page, or with
`invest setting base_currency GBP`; any currency the ECB publishes works. Soroban fetches its daily rate
history from frankfurter.dev.

- History converts at each day's rate: net worth over time, deposits on the day they were made, returns,
  and the QQQ and SPY comparison.
- Today's figures convert at today's rate.
- Cost basis converts at today's rate, so a gain in a base other than USD is close, not exact.
- A locked balance keeps the rate of the day you entered it, until you enter a new one.
- Prices stay in their own currency.

## Pages

| Page | What it answers |
|---|---|
| Overview | positions, equity and loan, net worth (accessible and locked), leverage, what needs attention, concentration, value over time, allocation by sector, theme, country and currency |
| Plan | your sell-off plan for a margin account: you pick a core holding and a sale order, and the page gives the price of the core at which each sale is due, so the core can always repeat its worst day since listing without a margin call |
| Holdings | every name with weight, value, P/L, conviction, P/E, FCF yield, margin of safety to your saved value, thesis age, this year's review and the next earnings date |
| Ticker | the thesis and its versions, the Value card with an intrinsic value tool, your result so far, sell triggers, the annual report check, decisions, fills, notes and agent proposals |
| Reviews | the reading tracker (annual report and thesis check per name) and every open item |
| Journal | every buy, sell and pass with the reason and the price move since |
| Stress test | **Crash in one stock** (drawdowns since listing, the price at which IBKR calls the loan, the deposit or sale that survives a fall) and **Whole account falls** (move the market, a sector or one name) |
| Performance | the IBKR account against the money put in, with QQQ and SPY bought on the same days with the same deposits: growth, falls, wins and losses, and a forecast |
| Costs | what IBKR charged and why: commission, options before and after costs, margin interest, and Fixed against Tiered pricing |
| Accounts & sync | accounts, holdings, balances, the IBKR setup, your rules, exchange rates and the base currency |
| Activity | every change, by you, an agent or the system, with the before and after |

`Ctrl K` (or `/`) jumps to any ticker or page. Every table sorts by its headings. The Performance, Costs
and Stress test pages need an IBKR Flex account; they show one line until the first sync.

## Valuing a name

The Value card works from annual reports in SEC EDGAR: 5 years of margins, free cash flow, ROE, per-share
figures, P/E, P/FCF, P/B, net cash and buybacks. The intrinsic value tool discounts 10 years of free cash
flow per share plus an exit multiple, and shows the growth rate today's price assumes. "Save as my value"
records your figure; Holdings and Reviews then show the margin of safety. `invest value MSFT` prints the
same figures and a DCF run.

SEC EDGAR asks every client to name a contact: set it once with
`invest edgar --user-agent "Your Name you@example.com"`.

## Keeping it current

`invest daily` refreshes exchange rates, prices, daily closes, the earnings calendar and SEC figures, and
backs up the DB. It never syncs IBKR. Run it from a scheduler:

```
# Windows Task Scheduler: run tools\daily.pyw with the venv's pythonw.exe
# cron (Tuesday to Saturday, 08:15, after each US trading day):
15 8 * * 2-6  cd /path/to/soroban && .venv/bin/python -m invest daily
```

Backups: `data/backups` keeps 14 daily copies, and the `backup_offsite_dir` setting gets one copy a week.
`invest export` writes an Excel copy to the `export_path` setting (default your Documents folder).

## Agents

Agents read and write through the `invest` CLI with `--actor agent:<name>`. They can add notes, figures,
review marks and watchlist names, flag sell triggers and propose thesis changes. Theses, decisions, rules,
balances, settings and the plan stay yours: the store refuses them from an agent. Every write lands in the
Activity log with its author. `invest brief` gives an agent the whole state in one read. `CLAUDE.md` is the
agent guide, and a git-ignored `CLAUDE.local.md` beside it can hold your own notes for agents.

## Your data

Everything lives in `data/`, which git ignores: the DB, backups and any raw statements. `INVEST_DB` or
`--db` points the app at another DB file.

## Development

```
pip install -r requirements-dev.txt
python -m playwright install chromium
python -m pytest -q
python tools/shot.py overview plan          # screenshots into INVEST_SHOTS
python tools/clicks.py                      # clicks every control on every page, on a DB copy
```

## Not financial advice

Soroban is a record-keeping and arithmetic tool. Its figures come from your data and public sources, and
can be wrong. Nothing on the page or in its output is a recommendation to buy or sell anything.

## Licence

MIT. See `LICENSE`.
