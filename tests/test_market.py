import unittest

from app.market import (
    MarketError,
    atr,
    backtest,
    bollinger,
    ema,
    macd,
    patterns,
    rsi,
    sma,
    support_resistance,
)


def series(values):
    return [
        {"t": i, "o": v, "h": v + 0.01, "l": v - 0.01, "c": v, "v": 0}
        for i, v in enumerate(values)
    ]


class IndicatorTest(unittest.TestCase):
    def test_sma_is_none_until_the_window_fills(self):
        out = sma([1, 2, 3, 4], 2)
        self.assertEqual(out[0], None)
        self.assertAlmostEqual(out[1], 1.5)
        self.assertAlmostEqual(out[3], 3.5)

    def test_ema_follows_a_rising_series_upward(self):
        out = ema([float(i) for i in range(1, 40)], 10)
        self.assertIsNone(out[8])
        self.assertIsNotNone(out[9])
        self.assertLess(out[9], out[20])

    def test_rsi_bounds(self):
        up = rsi([float(i) for i in range(1, 60)], 14)
        down = rsi([float(60 - i) for i in range(1, 60)], 14)
        self.assertAlmostEqual(up[-1], 100.0)
        self.assertAlmostEqual(down[-1], 0.0)

    def test_bollinger_brackets_the_price(self):
        closes = [1.0, 1.1, 0.9, 1.05, 0.95] * 6
        upper, middle, lower = bollinger(closes, 5, 2.0)
        self.assertGreater(upper[-1], middle[-1])
        self.assertLess(lower[-1], middle[-1])

    def test_macd_line_matches_ema_difference(self):
        closes = [float(i) for i in range(1, 80)]
        line, signal, hist = macd(closes)
        fast, slow = ema(closes, 12), ema(closes, 26)
        self.assertAlmostEqual(line[-1], fast[-1] - slow[-1])
        self.assertIsNotNone(signal[-1])
        self.assertAlmostEqual(hist[-1], line[-1] - signal[-1])

    def test_atr_is_positive(self):
        rows = series([1.0 + 0.001 * i for i in range(40)])
        self.assertGreater(atr(rows, 14)[-1], 0)


class BacktestTest(unittest.TestCase):
    def test_flat_series_never_trades(self):
        rows = series([1.0] * 80)
        result = backtest(rows, "rsi", 0.0002)
        self.assertEqual(result["trades"], 0)

    def test_unknown_rule_is_refused(self):
        with self.assertRaises(MarketError):
            backtest(series([1.0] * 80), "magic")

    def test_short_series_is_refused(self):
        with self.assertRaises(MarketError):
            backtest(series([1.0] * 20), "rsi")

    def test_a_trend_series_produces_a_report(self):
        closes = [1.0 + 0.002 * i for i in range(200)]
        result = backtest(series(closes), "sma", 0.0002)
        self.assertEqual(result["candles"], 200)
        self.assertIn("profit_factor", result)
        self.assertIn("max_drawdown", result)


class ShapeTest(unittest.TestCase):
    def test_doji_is_detected(self):
        rows = [{"t": 1, "o": 1.0, "h": 1.05, "l": 0.95, "c": 1.001, "v": 0}] * 3
        names = [name for name, _t, _w in patterns(rows, 3)]
        self.assertIn("doji", names)

    def test_levels_come_back_clustered(self):
        closes = [1.0 + 0.01 * (i % 5) for i in range(60)]
        levels = support_resistance(series(closes))
        self.assertTrue(levels)
        self.assertTrue(all(hits >= 1 for _level, hits in levels))


if __name__ == "__main__":
    unittest.main()
