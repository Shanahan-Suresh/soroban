# Connecting Interactive Brokers

Soroban reads an IBKR account through the **Flex Web Service**: one request per sync returns an XML
statement with positions, trades, daily equity and cash. It never logs in to your account and cannot trade.

## 1. Make the Flex query

In the IBKR portal, open **Performance & Reports → Flex Queries** and make an **Activity Flex Query**.

| Setting | Value |
|---|---|
| Format | XML |
| Period | Last 365 Calendar Days (the longest the service allows) |
| Date format | yyyyMMdd |
| Time format | HHmmss, with a `;` separator |
| Include canceled trades | No |

Turn on these sections. In each one, select all fields: the parser reads the ones in the second column.

| Section | Options | Fields Soroban reads |
|---|---|---|
| Account Information | | `currency` (the account's base currency) |
| Open Positions | Summary | `symbol`, `underlyingSymbol`, `assetCategory`, `subCategory`, `position`, `markPrice`, `multiplier`, `currency`, `fxRateToBase`, `costBasisMoney`, `costBasisPrice`, `fifoPnlUnrealized`, `putCall`, `strike`, `expiry`, `openDateTime`, `description`, `conid`, `isin`, `listingExchange` |
| Trades | Execution | `tradeID`, `tradeDate`, `symbol`, `underlyingSymbol`, `assetCategory`, `buySell`, `quantity`, `tradePrice`, `currency`, `fxRateToBase`, `ibCommission`, `fifoPnlRealized`, `multiplier` |
| Unbundled Commission Details | | `tradeID`, `totalCommission`, and the broker, clearing, exchange and regulatory charges (the Costs page) |
| Cash Transactions | Dividends, Withholding Tax, Broker Interest Paid and Received, Other Fees, Deposits & Withdrawals; Detail | `type`, `dateTime`, `amount`, `currency`, `fxRateToBase`, `symbol`, `transactionID`, `description` |
| Tier Interest Details | | `valueDate`, `currency`, `rate`, `totalPrincipal`, `totalInterest`, `fxRateToBase` (margin interest by day) |
| Net Asset Value (NAV) in Base | | `reportDate`, `total`, `cash`, `stock`, `options` (daily equity: the Performance page) |
| Change in NAV | | `endingValue`, `fromDate`, `toDate` |

Save the query and note its **Query ID**.

## 2. Turn on the Flex Web Service

Open **Settings → Account Settings → Flex Web Service**, turn it on and generate a **token**. The token
is a password to your statements: keep it out of files, chats and shell history.

## 3. Tell Soroban

On the Accounts page, add an account of the type "Interactive Brokers, synced by Flex statement", then
press **IBKR setup** and enter the Query ID. From the command line:

```
python -m invest account add --name "Interactive Brokers" --kind tradeable --currency USD --sync-mode flex --broker IBKR
python -m invest ibkr setup --query-id 123456
```

Soroban never saves the token. On each sync it reads it from one of two places:

1. the `IBKR_FLEX_TOKEN` environment variable, or
2. the output of a command you set, for example one that reads your password manager:
   `python -m invest ibkr setup --token-command "op read op://Private/IBKR Flex/token"`

`python -m invest ibkr` shows the query ID and where the token comes from, never the token.

## 4. Sync

Press **Sync IBKR now** on the Accounts page, or run `python -m invest sync ibkr`. A sync makes one request.
Soroban refuses another within 6 hours (the `ibkr_min_hours` rule), because IBKR locks a token out after
too many requests (error 1025).

## History older than 365 days

The Flex service stops at 365 days. Older trades, interest and daily NAV come from the portal once, saved
as JSON, and `python -m invest statement import --file <file>` reads them (a rerun skips rows already stored):

- a yearly **Activity Statement** (the HTML view): `{"year": 2025, "tables": {"tblTransactions": [[class, cell, ...], ...], "tblCombInt": [...]}}`,
  each row its class name and its cell texts;
- **PortfolioAnalyst** daily NAV (Performance, Daily, Inception, TWR): `{"rows": [[day, nav_usd, twr_pct], ...]}`.

`invest/importers/ibkr_statement.py` describes both shapes. Without these files, history starts at the
first Flex sync.
