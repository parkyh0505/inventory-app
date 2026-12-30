import random
import unittest
from unittest import mock

import bot


def mk(prices):
    return [{"date": str(i), "open": p, "close": p} for i, p in enumerate(prices)]


class BotTest(unittest.TestCase):
    def test_uptrend_profits_and_downtrend_stays_in_cash(self):
        up, down = mk([100 + i for i in range(100)]), mk([200 - i for i in range(100)])
        self.assertGreater(bot.backtest(up, 10, 20, 100)["return"], 0)
        self.assertEqual(bot.backtest(down, 10, 20, 100)["trades"], 0)

    def test_no_lookahead(self):
        # 급등 당일에는 살 수 없고, 다음 날 시가에 사야 한다
        c = mk([100.0] * 20 + [200.0] * 5)
        r = bot.backtest(c, 10, 11, 25, cost=0)
        self.assertEqual((r["trades"], r["return"]), (1, 0))

    def test_costs_and_drawdown(self):
        r = bot.buy_and_hold(mk([100.0, 50.0, 100.0]), 0, 3, cost=0.01)
        self.assertAlmostEqual(r["return"], 0.99 ** 2 - 1)
        self.assertAlmostEqual(r["mdd"], 0.99 * 0.5 - 1)

    def test_window_choice_ignores_test_period(self):
        rnd, p = random.Random(1), [100.0]
        for _ in range(999):
            p.append(p[-1] * (1 + rnd.gauss(0, 0.03)))
        a = bot.evaluate(mk(p))
        b = bot.evaluate(mk(p[:700] + [x * 3 for x in reversed(p[700:])]))
        self.assertEqual((a["window"], a["train"]), (b["window"], b["train"]))

    def test_rebalance_round_trip(self):
        s = {"cash": 1000.0, "coin": 0.0}
        self.assertEqual([bot.rebalance(s, t, 10) for t in (True, True, False)],
                         ["매수", "유지", "매도"])
        self.assertAlmostEqual(s["cash"], 1000 * (1 - bot.COST) ** 2)

    def test_fetch_paginates_sorts_and_drops_today(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        rows = [{"candle_date_time_utc": (now - timedelta(days=i)).strftime("%Y-%m-%dT00:00:00"),
                 "opening_price": i, "trade_price": i} for i in range(450)]

        def fake(path, market, count, to=None):
            left = [r for r in rows if to is None or r["candle_date_time_utc"] + "Z" < to]
            return left[:count]
        with mock.patch.object(bot, "get", fake), mock.patch.object(bot.time, "sleep"):
            c = bot.fetch_candles("KRW-BTC", 300)
        self.assertEqual([x["close"] for x in c], list(range(300, 0, -1)))


if __name__ == "__main__":
    unittest.main()
