"""Offline tests - no network, no API keys. Run: python3 -m unittest discover -s tests"""
import unittest

from backtest import Result, Trade, backtest_entry, render, simulate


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


if __name__ == "__main__":
    unittest.main()
