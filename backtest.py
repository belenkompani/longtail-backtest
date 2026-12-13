#!/usr/bin/env python3
"""Long Tail Ledger - a survivorship-honest backtester for Solana long-tail tokens.

The point of this tool is not to pretend a strategy is profitable. It answers one
question a trader actually has: if I had bought the long tail on a dip, what would
have happened, and how many of those tokens are still alive today?

Data source: CoinGecko public REST API (no key required, free tier).
Stdlib only: Python 3.10+, urllib, json, statistics.

Usage:
    python3 backtest.py                    # default: 20 tokens, 30 days
    python3 backtest.py --limit 40 --days 60
    python3 backtest.py --json             # machine-readable brief on stdout
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time

import solana_risk
import urllib.error
import urllib.request
from dataclasses import dataclass, field, asdict

API = "https://api.coingecko.com/api/v3"
UA = "longtail-ledger/0.1 (hackathon build; research use)"
PAUSE = 2.2  # free tier is rate limited; sequential calls with a pause beat 429s


def http_json(path: str, retries: int = 3) -> object:
    """GET an API path and decode JSON, retrying on 429/5xx with backoff."""
    url = f"{API}{path}"
    last = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # noqa: PERF203
            last = exc
            if exc.code in (429, 500, 502, 503):
                time.sleep(min(60, 5 * 2 ** (attempt - 1)))
                continue
            raise
    raise RuntimeError(f"giving up on {url}: {last}")


def universe(limit: int) -> list[dict]:
    """Long-tail universe: Solana ecosystem tokens, ranked by market cap, minus the giants."""
    rows = http_json(
        "/coins/markets?vs_currency=usd&category=solana-ecosystem&order=market_cap_desc"
        f"&per_page={min(limit * 4, 250)}&page=1&sparkline=false"
    )
    # The long tail is what every dashboard skips: below the top 15 by market cap.
    tail = [r for r in rows if r.get("market_cap") and r["market_cap"] > 0][15 : 15 + limit]
    return [
        {
            "id": r["id"],
            "symbol": (r.get("symbol") or "?").upper(),
            "name": r.get("name") or "?",
            "market_cap": r["market_cap"],
            "rank": r.get("market_cap_rank"),
        }
        for r in tail
    ]


ALLOWED_DAYS = (1, 7, 14, 30, 90, 180, 365)


def ohlc(coin_id: str, days: int) -> list[list[float]]:
    """Raw candles [ts, open, high, low, close] from CoinGecko.

    The free tier changes granularity with the window: days=30 returns 4-hour candles,
    days=90/180/365 return coarser ones. Callers that think in days must resample - see
    `to_daily`. Only the values in ALLOWED_DAYS are accepted by the public API.
    """
    return http_json(f"/coins/{coin_id}/ohlc?vs_currency=usd&days={days}")


def to_daily(candles: list[list[float]]) -> list[list[float]]:
    """Resample any intraday candles into one candle per UTC day.

    Keeps the rule honest: "7-day high" and "hold 14 days" mean calendar days, not
    however many bars CoinGecko happened to return for the requested window.
    """
    days: dict[int, list[float]] = {}
    for ts, o, h, low, c in candles:
        key = int(ts) // 86_400_000
        if key not in days:
            days[key] = [ts, o, h, low, c]
        else:
            row = days[key]
            row[2] = max(row[2], h)
            row[3] = min(row[3], low)
            row[4] = c
    return [days[k] for k in sorted(days)]


@dataclass
class Trade:
    symbol: str
    entry_ts: int
    entry_price: float
    exit_ts: int
    exit_price: float
    pnl_pct: float
    max_drawdown_pct: float
    coin_id: str = ""
    hold_days_actual: int = 0
    mint: str = "not checked"
    mint_authority: str = "not checked"
    freeze_authority: str = "not checked"
    risk: str = "not checked"
    risk_note: str = ""

    @property
    def won(self) -> bool:
        return self.pnl_pct > 0


@dataclass
class Result:
    days: int
    rule: str
    attempted: int = 0
    priced: int = 0
    signals: int = 0
    unclosed: int = 0
    truncated: int = 0
    completed: int = 0
    dead: int = 0
    errors: int = 0
    last_error: str = ""
    wins: int = 0
    trades: list[Trade] = field(default_factory=list)

    @property
    def win_rate(self) -> float:
        return (self.wins / self.completed * 100) if self.completed else 0.0

    @property
    def avg_pnl(self) -> float:
        return statistics.fmean(t.pnl_pct for t in self.trades) if self.trades else 0.0

    @property
    def worst(self) -> float:
        return min((t.pnl_pct for t in self.trades), default=0.0)


def backtest_entry(candles: list[list[float]], lookback: int = 7, drop_pct: float = 15.0):
    """Signal: price is >= drop_pct below its `lookback`-day high, and still trading.

    Returns (index, entry_price) of the first qualifying candle, or None.
    """
    for i in range(lookback, len(candles)):
        window = [c[2] for c in candles[i - lookback : i]]  # highs
        if not window:
            continue
        high = max(window)
        price = candles[i][4]
        if high > 0 and (high - price) / high * 100 >= drop_pct:
            return i, price
    return None


def simulate(coin: dict, candles: list[list[float]], hold_days: int = 14) -> Trade | None:
    hit = backtest_entry(candles)
    if not hit:
        return None
    i, entry = hit
    exit_i = min(i + hold_days, len(candles) - 1)
    if exit_i <= i or entry <= 0:
        return None
    # A signal near the end of the window is held for fewer days than the rule asks for.
    # That is a property of the sample, not of the strategy, so it is recorded per trade.
    held_days = (candles[exit_i][0] - candles[i][0]) // 86_400_000
    exit_price = candles[exit_i][4]
    peak = entry
    max_dd = 0.0
    for c in candles[i : exit_i + 1]:
        peak = max(peak, c[2])
        if peak > 0:
            max_dd = max(max_dd, (peak - c[3]) / peak * 100)
    return Trade(
        symbol=coin["symbol"],
        coin_id=coin.get("id", ""),
        entry_ts=candles[i][0],
        entry_price=round(entry, 6),
        exit_ts=candles[exit_i][0],
        exit_price=round(exit_price, 6),
        pnl_pct=round((exit_price - entry) / entry * 100, 2),
        max_drawdown_pct=round(max_dd, 2),
        hold_days_actual=int(held_days),
    )


def run(limit: int, days: int, pause: float = PAUSE, rpc: bool = True) -> Result:
    res = Result(
        days=days,
        rule=(
            f"enter when price is >=15% below its 7-day high; hold 14 days; "
            f"universe = Solana ecosystem tokens ranked 16..{15 + limit} by market cap"
        ),
    )
    for coin in universe(limit):
        res.attempted += 1
        try:
            candles = ohlc(coin["id"], days)
        except Exception as exc:  # noqa: BLE001 - API failure, not evidence about the token
            # A rate limit or timeout says nothing about whether the token is alive, so it must
            # not be folded into the survivorship count.
            res.errors += 1
            res.last_error = f"{coin['symbol']}: {exc}"[:160]
            continue
        candles = to_daily(candles) if candles else candles
        if not candles or len(candles) < 10:
            res.dead += 1  # no survivorship bias: missing history is counted, not skipped
            continue
        res.priced += 1
        fired = backtest_entry(candles) is not None
        if fired:
            res.signals += 1
        trade = simulate(coin, candles)
        if trade is None:
            # The rule fired but the window ended before the 14-day hold could close.
            # Counting those as losses or dropping them silently would both be wrong.
            if fired:
                res.unclosed += 1
            continue
        if trade.hold_days_actual < 14:
            res.truncated += 1
        res.completed += 1
        res.trades.append(trade)
        if trade.won:
            res.wins += 1
        time.sleep(pause)
    if rpc and res.trades:
        # Price history cannot see who can still mint or freeze a token; the
        # Solana RPC can, and only for the tokens this run actually traded.
        solana_risk.annotate(res.trades, pause=pause)

    return res


def render(res: Result) -> str:
    rows = "\n".join(
        "<tr>"
        f"<td>{t.symbol}</td><td class='num'>{t.entry_price}</td>"
        f"<td class='num'>{t.exit_price}</td><td class='num'>{t.pnl_pct:+.2f}%</td>"
        f"<td class='num'>{t.max_drawdown_pct:.2f}%</td>"
        f"<td class='num'>{t.hold_days_actual}d</td>"
        f"<td title='{t.mint} {t.risk_note}'>{t.risk}</td></tr>"
        for t in sorted(res.trades, key=lambda x: x.pnl_pct, reverse=True)
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Long Tail Ledger</title>
<style>
body{{font:15px/1.6 system-ui,sans-serif;margin:40px auto;max-width:860px;color:#15181d}}
h1{{font-size:26px;margin:0 0 6px}} .sub{{color:#5a6270;margin:0 0 22px}}
.kpis{{display:flex;gap:14px;flex-wrap:wrap;margin:0 0 26px}}
.kpi{{border:1px solid #dfe3ea;border-radius:10px;padding:12px 16px;min-width:120px}}
.kpi b{{display:block;font-size:22px}} table{{border-collapse:collapse;width:100%}}
th,td{{border-bottom:1px solid #e7eaf0;padding:8px 10px;text-align:left}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}
.note{{color:#5a6270;font-size:13px;margin-top:26px}}
</style></head><body>
<h1>Long Tail Ledger</h1>
<p class="sub">Survivorship-honest backtest of a dip-buy rule on Solana long-tail tokens.
Rule: {res.rule}. Window: {res.days} days.</p>
<div class="kpis">
<div class="kpi"><b>{res.attempted}</b>tokens scanned</div>
<div class="kpi"><b>{res.priced}</b>had usable price history</div>
<div class="kpi"><b>{res.signals}</b>entry rule fired</div>
<div class="kpi"><b>{res.unclosed}</b>could not close inside the window</div>
<div class="kpi"><b>{res.truncated}</b>held shorter than 14 days (window too short)</div>
<div class="kpi"><b>{res.dead}</b>no usable history (counted, not skipped)</div>
<div class="kpi"><b>{res.errors}</b>API failures (not counted as dead)</div>
<div class="kpi"><b>{res.win_rate:.0f}%</b>win rate over {res.completed} closed trades</div>
<div class="kpi"><b>{res.avg_pnl:+.1f}%</b>average P&amp;L</div>
<div class="kpi"><b>{res.worst:+.1f}%</b>worst outcome</div>
</div>
{f"<p class='note'>Warning: {res.errors} price requests failed ({res.last_error}). Those tokens are neither counted as dead nor dropped from the universe - rerun with a longer pause before trusting the win rate.</p>" if res.errors else ""}
<table><thead><tr><th>Token</th><th class="num">Entry</th><th class="num">Exit</th>
<th class="num">P&amp;L</th><th class="num">Max drawdown</th><th class="num">Held</th>
<th>On-chain risk</th></tr></thead>
<tbody>{rows or "<tr><td colspan=7>no signals in this window</td></tr>"}</tbody></table>
<p class="note">Prices from the CoinGecko API; the risk column comes from Solana mainnet
`getAccountInfo` on each traded token's mint - a live mint authority can inflate supply, a live
freeze authority can freeze holders. Unchecked or unreachable is reported as `unknown`, never as
safe. This is not investment advice and shows no fees or slippage. Tokens with missing history
are reported instead of dropped.</p>
</body></html>"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--limit", type=int, default=20, help="tokens in the long-tail window")
    ap.add_argument("--days", type=int, default=30,
                    help=f"history window; the public API only accepts {ALLOWED_DAYS}")
    ap.add_argument("--json", action="store_true", help="print JSON instead of writing HTML")
    ap.add_argument("--out", default="out/report.html", help="HTML output path")
    ap.add_argument("--pause", type=float, default=PAUSE,
                    help="seconds between API calls; raise it if the free tier rate limits")
    ap.add_argument("--no-rpc", action="store_true",
                    help="skip the Solana RPC risk column (offline runs, quick sweeps)")
    args = ap.parse_args(argv)

    if args.days not in ALLOWED_DAYS:
        ap.error(f"--days must be one of {ALLOWED_DAYS}; the public CoinGecko API rejects "
                 f"other values with 400 Invalid days parameter")
    res = run(args.limit, args.days, args.pause, rpc=not args.no_rpc)
    if args.json:
        payload = asdict(res)
        payload.update(
            win_rate=round(res.win_rate, 1),
            avg_pnl=round(res.avg_pnl, 2),
            worst=res.worst,
        )
        print(json.dumps(payload, indent=2))
        return 0

    import os

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(render(res))
    print(
        f"{res.attempted} scanned, {res.priced} priced, {res.signals} signals, "
        f"{res.unclosed} could not close in window, {res.completed} closed, {res.dead} without "
        f"history, {res.errors} API failures | {res.win_rate:.0f}% wins, "
        f"avg {res.avg_pnl:+.1f}%, worst {res.worst:+.1f}% -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
