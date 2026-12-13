# Long Tail Ledger

A survivorship-honest backtester for dip-buying Solana long-tail tokens.

Most backtests of "buy the dip" on small-cap tokens report a great win rate for a simple
reason: the tokens that went to zero are no longer in the list they backtest against. This
tool keeps them in the count. A token that gives a signal but has no usable price history
is reported as `no usable history`, not dropped from the sample.

Built for the **Long Tail: Trading & Financial Markets** track of the Superteam × CoinGecko
hackathon. Built from 13 Dec 2026, standard library only, no API keys, no paid services.

## What it answers

> If I had bought the Solana long tail after a 15% drawdown from its 7-day high and held
> for 14 days, what would have happened — and how many of those tokens are still tradeable?

## Run it

```bash
python3 -m unittest discover -s tests -t .   # 9 offline tests, no network, no keys
python3 backtest.py --limit 6 --days 30      # small run, writes out/report.html
python3 backtest.py --limit 25 --days 60 --pause 6   # wider sweep, gentler on the free tier
python3 backtest.py --json --limit 10        # machine-readable brief on stdout
```

Requires Python 3.10+. No dependencies to install.

## The rule, stated exactly

* **Universe** — CoinGecko category `solana-ecosystem`, ranked by market cap, taking ranks
  16…15+N. Ranks 1–15 are skipped: that is the part every dashboard already covers.
* **Signal** — on day *i*, if the close is ≥ 15 % below the highest high of the previous
  7 days, enter at that close.
* **Exit** — 14 days later, or at the last available day if the series ends earlier.
* **Days mean calendar days.** CoinGecko returns 4-hour candles for `days=30` and coarser bars
  for longer windows, so every series is resampled into one candle per UTC day (`to_daily`)
  before the rule is applied. Without that, a "7-day high" on a 30-day window would silently
  mean a 28-hour high.
* **Risk metric** — maximum drawdown from the running peak between entry and exit.
* **Survivorship handling** — a token whose OHLC series is missing or shorter than 10 candles
  is counted in `no usable history` and stays out of the win-rate denominator, but is printed.
  It is never silently skipped.
* **API failures are not survivorship** — a 429 or a timeout says nothing about whether a token
  is alive, so failed requests are counted separately in `API failures` and the report prints a
  warning naming the last failure. A run with failures is flagged, not quietly averaged.

## What a run prints

```
25 scanned, 19 priced, 10 signals, 0 could not close in window, 10 closed, 0 without history,
6 API failures | 20% wins, avg -5.7%, worst -16.8% -> out/report.html
```

The funnel is reported stage by stage, because collapsing it is how backtests lie:

| Counter | Meaning |
|---|---|
| `scanned` | tokens taken from the long-tail slice |
| `priced` | had ≥ 10 usable daily candles |
| `signals` | the entry rule fired |
| `closed` / `unclosed` | trade completed vs. entry on the final day, no room to exit |
| `truncated` | closed, but held fewer than 14 days because the window ended |
| `no usable history` | no candles at all — the survivorship counter |
| `API failures` | request failed; says nothing about the token |

The HTML board lists every closed trade with entry, exit, P&L, max drawdown, **actual days
held**, and an on-chain risk column.

### The same rule, one parameter set, two windows

Both runs below are the same code on the same day (2026-12-13), differing only in `--days`:

| Window | Scanned | Priced | Signals | Closed | No history | API failures | Win rate | Avg | Worst |
|---|---|---|---|---|---|---|---|---|---|
| `--days 30` | 25 | 19 | 10 | 10 | 0 | 6 | 20% | −5.7% | −16.8% |
| `--days 90` | 25 | 20 | 11 | 11 | 0 | 5 | 0% | −37.9% | −47.8% |

Widening the window does not rescue the rule — it deepens the loss. A backtester tuned to look
good would have reported only the first row. This one reports both, which is the entire argument
for keeping the dead tokens in the sample.

## Where the numbers come from

| Figure | CoinGecko endpoint |
|---|---|
| Universe and market-cap ranking | `/coins/markets?category=solana-ecosystem&order=market_cap_desc` |
| OHLC candles, resampled to UTC days in code | `/coins/{id}/ohlc?vs_currency=usd&days=N` |

Public endpoints, free tier, no key. Two free-tier constraints are encoded in the tool, because
both produced wrong results before they were handled:

* `days` only accepts **1, 7, 14, 30, 90, 180, 365**. Anything else (60, `max`) is rejected with
  `400 Invalid days parameter`; `max` needs a paid plan. `--days` validates this up front.
* Granularity follows the window: 30 d → 4-hour bars, 90/180/365 d → coarser bars. Hence the
  resampling above.

Requests are sequential with a 2.2 s pause (configurable with `--pause`) and exponential backoff
on 429/5xx, so the run does not hammer the API.

## Honest limits

* **Sample size.** A default run covers a handful of tokens over one window. The win rate is
  descriptive, not statistically significant — the board prints the trade count next to it.
* **No fees, no slippage, no liquidity check.** Long-tail tokens are thin; a 14-day hold at
  the printed exit price is optimistic for real size.
* **Delisting is inferred, not confirmed.** "No usable history" means CoinGecko returned no
  candles; it is strong evidence a token died or moved, not proof of a delisting event.
* **Free-tier rate limits.** The public endpoints throttle: a 25-token sweep at the default
  pause still hit 429s. `--pause` raises the delay between calls. If a run reports API failures,
  treat its win rate as incomplete and rerun — the report says so on the page.
* **Window vs resolution.** `days=30` gives accurate 4-hour bars but only ~30 days of history,
  which leaves about 9 evaluable days after the 7-day lookback and 14-day hold. Longer windows
  trade resolution for history on the free tier.
* **One rule.** Only the dip-buy rule above is implemented. Changing it means editing
  `backtest_entry` / `simulate`, which are covered by offline tests.
* **Short windows truncate the hold.** A signal that fires near the end of a 30-day window is
  exited on the last available day, not 14 days later. Those trades are counted in `truncated`
  and each row prints the days actually held, so the reader can see how much of the sample is
  really a 14-day test.

## On-chain risk column

`solana_risk.py` resolves each traded token's SPL mint (CoinGecko `platforms.solana`) and calls
Solana mainnet `getAccountInfo` (`jsonParsed`) on it:

* a live `mintAuthority` means someone can still inflate the supply,
* a live `freezeAuthority` means someone can freeze holder accounts,
* both null is reported as `authorities renounced`.

Some Solana-native tokens are listed on CoinGecko with only their wrapped versions (Jupiter
reports `ethereum` + `binance-smart-chain`), which is reported as `no on-chain mint found`
rather than guessed. Any RPC or lookup failure sets the cell to `unknown` and keeps the reason
in the row tooltip — an unreachable check is never shown as safe. `--no-rpc` skips the layer.
* **Not investment advice.**

## Layout

```
backtest.py            the tool: universe -> signals -> trades -> HTML/JSON brief
tests/test_backtest.py 9 offline tests for the signal, the trade math and the report
out/report.html        generated by a run (regenerable, not source)
```
