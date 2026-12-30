#!/usr/bin/env python3
"""업비트 추세추종 봇: 백테스트 + 모의매매 (실제 주문 기능 없음, 표준 라이브러리만 사용).

전략: 일봉 종가가 N일 이동평균보다 높으면 보유, 아니면 현금.
"""
import argparse
import json
import math
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://api.upbit.com/v1"
COST = 0.0005 + 0.0005  # 편도 비용: 수수료 0.05% + 슬리피지 가정 0.05%
WINDOWS = (10, 20, 30, 50, 100, 150, 200)
MIN_DAYS = 600
HERE = os.path.dirname(os.path.abspath(__file__))


def get(path, **params):
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def fetch_candles(market, days):
    """완성된 일봉만 오래된 순으로 반환한다."""
    rows, to = {}, None
    while len(rows) < days + 1:
        params = {"market": market, "count": 200}
        if to:
            params["to"] = to
        page = get("candles/days", **params)
        for c in page:
            rows[c["candle_date_time_utc"]] = c
        if len(page) < 200:
            break
        to = page[-1]["candle_date_time_utc"] + "Z"
        time.sleep(0.15)  # 요청 제한 준수
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    # 진행 중인 오늘 봉은 종가가 확정되지 않았으므로 제외
    return [
        {"date": k[:10], "open": float(c["opening_price"]), "close": float(c["trade_price"])}
        for k, c in sorted(rows.items()) if k[:10] < today
    ][-days:]


def want_long(candles, i, window):
    """i번째 봉 마감 시점에 알 수 있는 정보만으로 판단한다."""
    if i + 1 < window:
        return False
    avg = sum(c["close"] for c in candles[i + 1 - window:i + 1]) / window
    return candles[i]["close"] > avg


def stats(equity, trades=0):
    peak, mdd = equity[0], 0.0
    for e in equity:
        peak = max(peak, e)
        mdd = min(mdd, e / peak - 1)
    rets = [b / a - 1 for a, b in zip(equity, equity[1:])]
    mean = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
    return {"return": equity[-1] / equity[0] - 1, "mdd": mdd,
            "sharpe": mean / sd * math.sqrt(365) if sd else 0.0, "trades": trades}


def backtest(candles, window, start, end, cost=COST):
    """[start, end) 구간. 전날 종가로 판단하고 당일 시가에 체결한다 (미래 정보 사용 방지)."""
    cash, coin, trades, equity = 1.0, 0.0, 0, [1.0]
    for i in range(start, end):
        c, target = candles[i], want_long(candles, i - 1, window)
        if target and not coin:
            coin, cash, trades = cash * (1 - cost) / c["open"], 0.0, trades + 1
        elif not target and coin:
            cash, coin, trades = coin * c["open"] * (1 - cost), 0.0, trades + 1
        equity.append(cash + coin * c["close"])
    equity[-1] = cash + coin * candles[end - 1]["close"] * (1 - cost)  # 마지막에 청산 가정
    return stats(equity, trades)


def buy_and_hold(candles, start, end, cost=COST):
    coin = (1 - cost) / candles[start]["open"]
    equity = [1.0] + [coin * c["close"] for c in candles[start:end]]
    equity[-1] *= 1 - cost
    return stats(equity, 1)


def evaluate(candles):
    """앞 70%에서 이동평균 기간을 고르고, 고르는 데 쓰지 않은 뒤 30%로 검증한다."""
    if len(candles) < MIN_DAYS:
        raise SystemExit(f"일봉이 {len(candles)}개뿐입니다. 최소 {MIN_DAYS}개가 필요합니다.")
    start, split, end = max(WINDOWS), int(len(candles) * 0.7), len(candles)
    best = max(WINDOWS, key=lambda w: backtest(candles, w, start, split)["sharpe"])
    return {
        "window": best,
        "train_period": (candles[start]["date"], candles[split - 1]["date"]),
        "test_period": (candles[split]["date"], candles[-1]["date"]),
        "train": backtest(candles, best, start, split),
        "train_hold": buy_and_hold(candles, start, split),
        "test": backtest(candles, best, split, end),
        "test_hold": buy_and_hold(candles, split, end),
    }


def show(label, s):
    print(f"  {label}: 수익률 {s['return']:+8.1%} | 최대낙폭 {s['mdd']:7.1%} | "
          f"샤프 {s['sharpe']:5.2f} | 매매 {s['trades']}회")


def cmd_backtest(a):
    r = evaluate(fetch_candles(a.market, a.days))
    print(f"{a.market} - 선택된 이동평균: {r['window']}일 (편도 비용 {COST:.2%} 반영)")
    for key, name in (("train", "학습 구간"), ("test", "검증 구간")):
        print(f"[{name}] {' ~ '.join(r[key + '_period'])}")
        show("전략    ", r[key])
        show("단순보유", r[key + "_hold"])
    better = r["test"]["return"] > 0 and r["test"]["sharpe"] > r["test_hold"]["sharpe"]
    print("판정:", "검증 구간 통과. 모의매매로 더 확인하세요 (미래 수익 보장 아님)." if better
          else "검증 구간 미통과. 이 전략에 실제 돈을 쓰지 마세요.")


def rebalance(state, target, price):
    """모의 계좌를 목표 상태로 맞추고 수행한 동작을 반환한다."""
    if target and not state["coin"]:
        state["coin"], state["cash"] = state["cash"] * (1 - COST) / price, 0.0
        return "매수"
    if not target and state["coin"]:
        state["cash"], state["coin"] = state["coin"] * price * (1 - COST), 0.0
        return "매도"
    return "유지"


def cmd_paper(a):
    path = os.path.join(HERE, f"paper_{a.market}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = {"start": a.cash, "cash": a.cash, "coin": 0.0, "log": []}
    candles = fetch_candles(a.market, a.window)
    if len(candles) < a.window:
        raise SystemExit("일봉 데이터가 부족합니다.")
    price = float(get("ticker", markets=a.market)[0]["trade_price"])
    action = rebalance(state, want_long(candles, len(candles) - 1, a.window), price)
    total = state["cash"] + state["coin"] * price
    state["log"].append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         "action": action, "price": price, "total": total})
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    print(f"[모의] {a.market} {action} @ {price:,.0f}원 | 평가액 {total:,.0f}원 "
          f"({total / state['start'] - 1:+.2%})")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True)
    b = sub.add_parser("backtest", help="과거 데이터로 전략 검증")
    b.add_argument("--market", default="KRW-BTC")
    b.add_argument("--days", type=int, default=2000)
    b.set_defaults(func=cmd_backtest)
    t = sub.add_parser("paper", help="가상 돈으로 1회 판단/매매 (하루 한 번 실행)")
    t.add_argument("--market", default="KRW-BTC")
    t.add_argument("--window", type=int, required=True, help="백테스트에서 선택된 이동평균 일수")
    t.add_argument("--cash", type=float, default=1_000_000, help="최초 가상 원금")
    t.set_defaults(func=cmd_paper)
    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
