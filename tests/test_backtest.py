"""Offline tests - no network, no API keys. Run: python3 -m unittest discover -s tests"""
import unittest

import solana_risk
from backtest import ALLOWED_DAYS, Result, Trade, backtest_entry, render, simulate, to_daily


def candles(prices):
    """Build daily candles [ts, open, high, low, close] from a list of closes."""
    out = []
    for i, p in enumerate(prices):
        out.append([i * 86_400_000, p, p * 1.02, p * 0.98, p])
    return out


class TestSignal(unittest.TestCase):
    def test_no_signal_without_a_dip(self):
        cs = candles([100 + i for i in range(20)])
        self.assertIsNone(backtest_entry(cs))

    def test_signal_on_a_15_percent_drop(self):
        cs = candles([100] * 8 + [80])
        hit = backtest_entry(cs)
        self.assertIsNotNone(hit)
        idx, price = hit
        self.assertEqual(price, 80)
        self.assertGreaterEqual(idx, 7)

    def test_shallow_dip_is_ignored(self):
        cs = candles([100] * 8 + [90])  # only 10% below the high
        self.assertIsNone(backtest_entry(cs))


class TestSimulate(unittest.TestCase):
    def test_win_is_recorded(self):
        cs = candles([100] * 8 + [80] + [95] * 10)
        t = simulate({"symbol": "TOK"}, cs, hold_days=5)
        self.assertIsInstance(t, Trade)
        self.assertTrue(t.won)
        self.assertGreater(t.pnl_pct, 0)

    def test_loss_and_drawdown_are_recorded(self):
        cs = candles([100] * 8 + [80, 60, 55, 70])
        t = simulate({"symbol": "TOK"}, cs, hold_days=3)
        self.assertIsNotNone(t)
        self.assertLess(t.pnl_pct, 0)
        self.assertGreater(t.max_drawdown_pct, 0)

    def test_short_history_returns_none(self):
        self.assertIsNone(simulate({"symbol": "TOK"}, candles([100, 80])))


class TestResultMath(unittest.TestCase):
    def test_empty_result_does_not_divide_by_zero(self):
        r = Result(days=30, rule="x")
        self.assertEqual(r.win_rate, 0.0)
        self.assertEqual(r.avg_pnl, 0.0)
        self.assertEqual(r.worst, 0.0)

    def test_win_rate_counts_only_closed_trades(self):
        r = Result(days=30, rule="x", completed=2, wins=1,
                   trades=[Trade("A", 0, 1, 1, 2, 100.0, 5.0), Trade("B", 0, 1, 1, 0.5, -50.0, 60.0)])
        self.assertEqual(r.win_rate, 50.0)
        self.assertEqual(r.worst, -50.0)

    def test_render_reports_dead_tokens_instead_of_hiding_them(self):
        r = Result(days=30, rule="rule text", attempted=5, dead=2)
        html = render(r)
        self.assertIn("no usable history", html)
        self.assertIn("rule text", html)
        self.assertIn("CoinGecko", html)



class TestApiFailureIsNotSurvivorship(unittest.TestCase):
    """A rate limit says nothing about a token, so it must not be counted as dead."""

    def setUp(self):
        import backtest

        self.bt = backtest
        self._universe, self._ohlc = backtest.universe, backtest.ohlc
        good = candles([100] * 8 + [80] + [95] * 12)

        def fake_universe(limit):
            return [
                {"id": "boom", "symbol": "BOOM", "name": "Boom", "market_cap": 1, "rank": 16},
                {"id": "gone", "symbol": "GONE", "name": "Gone", "market_cap": 1, "rank": 17},
                {"id": "live", "symbol": "LIVE", "name": "Live", "market_cap": 1, "rank": 18},
            ]

        def fake_ohlc(coin_id, days):
            if coin_id == "boom":
                raise RuntimeError("HTTP Error 429: Too Many Requests")
            if coin_id == "gone":
                return []
            return good

        backtest.universe, backtest.ohlc = fake_universe, fake_ohlc
        backtest.PAUSE = 0

    def tearDown(self):
        self.bt.universe, self.bt.ohlc = self._universe, self._ohlc

    def test_counts_are_kept_apart(self):
        res = self.bt.run(3, 30, pause=0, rpc=False)
        self.assertEqual(res.attempted, 3)
        self.assertEqual(res.errors, 1)
        self.assertEqual(res.dead, 1)
        self.assertEqual(res.signals, 1)
        self.assertIn("429", res.last_error)

    def test_report_shows_failures_separately(self):
        res = self.bt.run(3, 30, pause=0, rpc=False)
        html = self.bt.render(res)
        self.assertIn("API failures", html)
        self.assertIn("429", html)


class TestDailyResampling(unittest.TestCase):
    """CoinGecko returns 4-hour candles for days=30; the rule is defined in calendar days."""

    def four_hour(self, day_prices):
        """day_prices: list of (day, [(o,h,l,c) x 6]) -> raw 4h candles."""
        out = []
        for day, bars in day_prices:
            for k, (o, h, l, c) in enumerate(bars):
                out.append([(day * 86_400_000) + k * 14_400_000, o, h, l, c])
        return out

    def test_merges_intraday_bars_into_one_utc_day(self):
        raw = self.four_hour([(0, [(10, 11, 9, 10.5), (10.5, 14, 10, 12), (12, 12, 3, 4)]),
                              (1, [(4, 8, 4, 7), (7, 9, 6, 8), (8, 8, 8, 8)])])
        daily = to_daily(raw)
        self.assertEqual(len(daily), 2)
        self.assertEqual(daily[0][1], 10)      # open = first open of the day
        self.assertEqual(daily[0][2], 14)      # high = max across the day
        self.assertEqual(daily[0][3], 3)       # low = min across the day
        self.assertEqual(daily[0][4], 4)       # close = last close of the day
        self.assertEqual(daily[1][4], 8)

    def test_already_daily_input_is_unchanged(self):
        daily = candles([100, 90, 80, 70])
        self.assertEqual(to_daily(daily), daily)

    def test_rule_counts_days_not_bars(self):
        # 6 bars per day: a high on day 0 and a 20% drop on day 8 must trigger,
        # while a naive bar-index lookback of 7 would only see day 1.
        days = [(d, [(100, 102, 98, 100)] * 6) for d in range(8)]
        days.append((8, [(100, 100, 78, 80)] + [(80, 80, 78, 80)] * 5))
        daily = to_daily(self.four_hour(days))
        hit = backtest_entry(daily, lookback=7, drop_pct=15.0)
        self.assertIsNotNone(hit)
        self.assertEqual(hit[0], 8)   # day 8, not bar 8

    def test_public_api_day_values(self):
        self.assertIn(30, ALLOWED_DAYS)
        self.assertNotIn(60, ALLOWED_DAYS)  # the public API answers 400 for this


class TestSolanaRisk(unittest.TestCase):
    """The risk column is on-chain data or an explicit unknown - never a silent pass."""

    ACCOUNT = {
        "data": {
            "parsed": {
                "type": "mint",
                "info": {
                    "mintAuthority": "BJE5MMbqXjVwjAF7oxwPYXnTXDyspzZyt4vwenNw5ruG",
                    "freezeAuthority": "7dGbd2QZcCKcTndnHcTL8q7SMVXAkp688NTQYwrRCrar",
                    "supply": 8458990995485846,
                    "decimals": 6,
                    "isInitialized": True,
                },
            }
        }
    }

    def test_parses_the_verified_mainnet_shape(self):
        info = solana_risk.parse_mint(self.ACCOUNT)
        self.assertTrue(info["found"])
        self.assertEqual(info["mint_authority"], self.ACCOUNT["data"]["parsed"]["info"]["mintAuthority"])
        self.assertEqual(info["decimals"], 6)

    def test_live_authorities_are_flagged(self):
        flags = solana_risk.risk_flags(solana_risk.parse_mint(self.ACCOUNT))
        self.assertEqual(flags, ["mint authority live", "freeze authority live"])

    def test_renounced_authorities_are_reported_as_renounced(self):
        renounced = {"data": {"parsed": {"type": "mint", "info": {
            "mintAuthority": None, "freezeAuthority": None, "supply": 1, "decimals": 9}}}}
        self.assertEqual(solana_risk.risk_flags(solana_risk.parse_mint(renounced)),
                         ["authorities renounced"])

    def test_missing_account_is_not_called_safe(self):
        self.assertEqual(solana_risk.risk_flags(solana_risk.parse_mint(None)),
                         ["no on-chain mint found"])

    def test_annotate_never_raises_and_marks_unknown(self):
        import backtest

        trade = backtest.Trade("FAIL", 0, 1.0, 1, 1.0, 0.0, 0.0, coin_id="broken")
        original = solana_risk.mint_index
        solana_risk.mint_index = lambda: (_ for _ in ()).throw(RuntimeError("429"))
        try:
            solana_risk.annotate([trade], pause=0, mints=None)
        finally:
            solana_risk.mint_index = original
        self.assertEqual(trade.risk, "unknown")
        self.assertIn("429", trade.risk_note)

    def test_annotate_records_a_live_mint(self):
        import backtest

        trade = backtest.Trade("LIVE", 0, 1.0, 1, 1.0, 0.0, 0.0, coin_id="jupiter")
        a = solana_risk.account_info
        solana_risk.account_info = lambda mint: self.ACCOUNT
        try:
            solana_risk.annotate([trade], pause=0,
                                 mints={"jupiter": "So11111111111111111111111111111111111111112"})
        finally:
            solana_risk.account_info = a
        self.assertEqual(trade.mint, "So11111111111111111111111111111111111111112")
        self.assertIn("mint authority live", trade.risk)

    def test_mint_index_keeps_only_solana_addresses(self):
        g = solana_risk._get_json
        solana_risk._get_json = lambda url: [
            {"id": "a", "platforms": {"solana": "MINT_A"}},
            {"id": "b", "platforms": {"ethereum": "0x1"}},
            {"id": "c", "platforms": {}},
        ]
        try:
            self.assertEqual(solana_risk.mint_index(), {"a": "MINT_A"})
        finally:
            solana_risk._get_json = g


class TestHonestFunnel(unittest.TestCase):
    """scanned / priced / signals / unclosed / closed must not be conflated."""

    def setUp(self):
        import backtest
        self.bt = backtest
        self._u, self._o = backtest.universe, backtest.ohlc
        backtest.universe = lambda limit: [
            {"id": "short", "symbol": "SHORT", "name": "Short", "market_cap": 1, "rank": 16}]
        # 12 days: the dip fires on day 8 but a 14-day hold cannot finish inside the window.
        prices = [100] * 8 + [80] + [85] * 3
        backtest.ohlc = lambda cid, days: candles(prices)
        backtest.PAUSE = 0

    def tearDown(self):
        self.bt.universe, self.bt.ohlc = self._u, self._o

    def test_signal_without_a_close_is_counted_as_unclosed(self):
        res = self.bt.run(1, 30, pause=0, rpc=False)
        self.assertEqual(res.priced, 1)
        self.assertEqual(res.signals, 1)
        # The rule exits on the last available day, so it closes - but held 3 days, not 14.
        self.assertEqual(res.completed, 1)
        self.assertEqual(res.truncated, 1)
        self.assertEqual(res.trades[0].hold_days_actual, 3)
        self.assertEqual(res.unclosed, 0)

if __name__ == "__main__":
    unittest.main()
