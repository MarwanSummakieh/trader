"""Frozen, retrospective daily-stock research; never imports a broker or ledger.

The six candidates and chronological partitions are defined before acquisition.
Only --refresh downloads. Default reruns use exactly the dated local cache.
This is a total-return adjusted-price research model, not an execution replica.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
from src.universe import STOCKS

STAMP = "20261012"
CACHE = ROOT / "cache" / f"daily_stocks_{STAMP}"
EXCLUDED = ("TQQQ", "SOXL", "UPRO", "SPXL", "TECL", "TNA", "UDOW", "UVXY")
UNIVERSE = tuple(t for t in STOCKS if t not in EXCLUDED)
START, END = "2014-01-01", "2026-10-10"
PARTITIONS = {
    "train": ("2015-01-01", "2021-12-31"),
    "validation": ("2022-01-01", "2024-12-31"),
    "recent": ("2025-01-01", "2026-10-09"),
    "all": ("2015-01-01", "2026-10-09"),
}
PARAMS = {
    "capital": 10000.0, "leverage": 1.0, "position_pct": 0.10,
    "risk_pct": 0.005, "portfolio_risk_pct": 0.025, "max_positions": 8,
    "slippage": 0.001, "sec_rate": 0.0000278, "taf_per_share": 0.000195,
    "taf_cap": 9.79, "minimum_prior_20d_volume": 500000,
}


@dataclass(frozen=True)
class Rule:
    name: str
    rsi_max: float
    hold_days: int
    market_gate: bool = False
    atr_stop: bool = False


# Frozen before downloading or inspecting the long sample. No grid follows.
RULES = (
    Rule("legacy_rsi5_hold10", 5, 10),
    Rule("rsi5_hold5", 5, 5),
    Rule("rsi10_hold5", 10, 5),
    Rule("rsi5_market_hold5", 5, 5, True),
    Rule("rsi10_market_hold5", 10, 5, True),
    Rule("rsi5_market_atr3_hold5", 5, 5, True, True),
)
FROZEN = {"universe": UNIVERSE, "excluded": EXCLUDED, "start": START, "end_exclusive": END,
          "partitions": PARTITIONS, "parameters": PARAMS,
          "rules": [asdict(r) for r in RULES],
          "selection": "highest train net return, rule name ascending breaks exact ties",
          "entry": "prior close RSI2 below threshold and close>SMA200; next session open",
          "exit": "close>SMA5 or maximum completed holding sessions; next session open",
          "priority": "lowest previous RSI2, then ticker ascending",
          "stop": "prior close minus 10% of prior close, or minus max(5% prior close,3 ATR14); no target/trail",
          "benchmark": "cash 0% and 100% SPY total-return buy/hold with same fills/exit costs"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    def encode(item):
        if isinstance(item, np.generic):
            return item.item()
        raise TypeError(f"Cannot serialize {type(item).__name__}")
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False, default=encode) + "\n", encoding="utf-8")


def acquire():
    import yfinance as yf
    CACHE.mkdir(parents=True, exist_ok=True)
    frozen_path = CACHE / "frozen_protocol.json"
    if frozen_path.exists():
        existing = json.loads(frozen_path.read_text(encoding="utf-8"))
        if existing != json.loads(json.dumps(FROZEN)):
            raise RuntimeError("Frozen protocol differs; refuse to overwrite acquired sample")
    else:
        write_json(frozen_path, FROZEN)
    if datetime.now(timezone.utc).date().isoformat() != "2026-10-12":
        raise RuntimeError("Acquisition is intentionally restricted to October 12, 2026 UTC")
    coverage = {}
    for ticker in UNIVERSE:
        path = CACHE / f"{ticker}.csv"
        if not path.exists():
            frame = yf.download(ticker, start=START, end=END, interval="1d", auto_adjust=True,
                                progress=False, threads=False)
            if isinstance(frame.columns, pd.MultiIndex):
                frame.columns = frame.columns.get_level_values(0)
            frame = frame[["Open", "High", "Low", "Close", "Volume"]].dropna()
            if frame.empty:
                raise RuntimeError(f"Missing daily prices for {ticker}")
            frame.index = pd.to_datetime(frame.index).tz_localize(None).normalize()
            frame.to_csv(path, index_label="Date")
        frame = pd.read_csv(path, index_col="Date", parse_dates=True)
        coverage[ticker] = {"rows": len(frame), "first": str(frame.index.min().date()),
                            "last": str(frame.index.max().date()), "sha256": digest(path)}
        print(f"Cached {ticker}: {len(frame)} daily sessions", flush=True)
    write_json(CACHE / "manifest.json", {"acquired_at_utc": datetime.now(timezone.utc).isoformat(),
               "provider": "Yahoo Finance via yfinance", "yfinance_version": yf.__version__,
               "auto_adjust": True, "frozen_protocol_sha256": digest(frozen_path),
               "coverage": coverage})


def load_data():
    manifest = json.loads((CACHE / "manifest.json").read_text(encoding="utf-8"))
    if json.loads((CACHE / "frozen_protocol.json").read_text(encoding="utf-8")) != json.loads(json.dumps(FROZEN)):
        raise RuntimeError("Protocol changed after acquisition")
    raw = {}
    for ticker in UNIVERSE:
        path = CACHE / f"{ticker}.csv"
        if digest(path) != manifest["coverage"][ticker]["sha256"]:
            raise RuntimeError(f"Cache changed for {ticker}")
        frame = pd.read_csv(path, index_col="Date", parse_dates=True)
        if not frame.index.is_monotonic_increasing or frame.index.duplicated().any():
            raise RuntimeError(f"Invalid dates for {ticker}")
        tolerance = frame.Close.abs()*1e-10
        if not ((frame[["Open", "High", "Low", "Close"]] > 0).all().all()
                and (frame.High+tolerance >= frame[["Open", "Close", "Low"]].max(axis=1)).all()
                and (frame.Low-tolerance <= frame[["Open", "Close", "High"]].min(axis=1)).all()):
            raise RuntimeError(f"Invalid OHLC for {ticker}")
        raw[ticker] = frame
    calendar = raw["SPY"].index
    frames = {}
    for ticker, frame in raw.items():
        close = frame.Close
        delta = close.diff()
        gain = delta.clip(lower=0).ewm(alpha=.5, adjust=False).mean()
        loss = (-delta).clip(lower=0).ewm(alpha=.5, adjust=False).mean()
        frame["rsi2"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
        frame["sma200"] = close.rolling(200).mean()
        frame["sma5"] = close.rolling(5).mean()
        tr = pd.concat((frame.High-frame.Low, (frame.High-close.shift()).abs(),
                        (frame.Low-close.shift()).abs()), axis=1).max(axis=1)
        frame["atr14"] = tr.ewm(alpha=1/14, adjust=False).mean()
        frame["volume20"] = frame.Volume.rolling(20).mean()
        frames[ticker] = frame.reindex(calendar)
    return frames, manifest


def sell_fee(price, qty):
    return price * qty * PARAMS["sec_rate"] + min(qty * PARAMS["taf_per_share"], PARAMS["taf_cap"])


def metrics(curve, trades, first, last, initial=10000.0, exposure=None):
    values = np.r_[initial, np.asarray(curve, dtype=float)]
    years = (last-first).days/365.25
    total = values[-1]/initial-1
    daily_ret = values[1:]/values[:-1]-1
    gains = sum(max(0, t["pnl"]) for t in trades)
    losses = -sum(min(0, t["pnl"]) for t in trades)
    return {"return_pct": total*100, "cagr_pct": ((1+total)**(1/years)-1)*100 if years else 0,
            "max_drawdown_pct": float(np.min(values/np.maximum.accumulate(values)-1)*100),
            "annualized_volatility_pct": float(np.std(daily_ret, ddof=1)*math.sqrt(252)*100),
            "trades": len(trades), "win_rate_pct": sum(t["pnl"]>0 for t in trades)/len(trades)*100 if trades else 0,
            "profit_factor": gains/losses if losses else None,
            "net_pnl": values[-1]-initial, "end_equity": float(values[-1]),
            "average_exposure_pct": float(np.mean(exposure)*100) if exposure else 0,
            "sell_fees": sum(t["fee"] for t in trades),
            "stop_exits": sum(t["reason"] == "stop" for t in trades),
            "gap_stop_exits": sum(t.get("gap_stop", False) for t in trades),
            "terminal_exits": sum(t["reason"] == "terminal" for t in trades)}


def simulate(frames, rule, start, end, slippage=.001, return_trades=False):
    calendar = frames["SPY"].index
    arrays = {ticker:frame.to_records(index=False) for ticker,frame in frames.items()}
    use = calendar[(calendar >= start) & (calendar <= end)]
    locs = {date:i for i,date in enumerate(calendar)}
    cash, capital = PARAMS["capital"], PARAMS["capital"]
    positions, trades, curve, exposures, last_marks = {}, [], [], [], {}
    max_initial_trade_risk = max_initial_portfolio_risk = 0.0

    def close(ticker, day, price, reason, gap=False):
        nonlocal cash, capital
        pos = positions.pop(ticker)
        fill = price*(1-slippage)
        fee = sell_fee(fill, pos["qty"])
        proceeds = fill*pos["qty"]-fee
        pnl = proceeds-pos["entry"]*pos["qty"]
        cash += proceeds
        capital += pnl
        trades.append({"ticker":ticker, "entry_date":str(pos["date"].date()),
                       "exit_date":str(day.date()), "entry":pos["entry"], "exit":fill,
                       "qty":pos["qty"], "pnl":pnl, "fee":fee, "reason":reason,
                       "gap_stop":gap, "initial_risk":pos["risk"]})

    for day in use:
        i = locs[day]
        if i == 0:
            raise ValueError("Need prior daily bar for signal")
        prev_day = calendar[i-1]
        exited = set()
        # Opening exits can free capital. Intraday stops cannot fund open fills.
        for ticker, pos in list(positions.items()):
            today, prev = arrays[ticker][i], arrays[ticker][i-1]
            if not np.isfinite(today.Open):
                continue
            if today.Open <= pos["stop"]:
                close(ticker, day, today.Open, "stop", True)
            elif (np.isfinite(prev.Close) and prev.Close > prev.sma5) or i-pos["i"] >= rule.hold_days:
                close(ticker, day, today.Open, "sma5" if prev.Close > prev.sma5 else "hold_limit")
            if ticker not in positions:
                exited.add(ticker)
        market = arrays["SPY"][i-1]
        gate = not rule.market_gate or market.Close > market.sma200
        candidates = []
        if gate:
            for ticker in UNIVERSE:
                if ticker in positions or ticker in exited:
                    continue
                prev, today = arrays[ticker][i-1], arrays[ticker][i]
                if (np.isfinite(today.Open) and np.isfinite(prev.rsi2) and prev.rsi2 < rule.rsi_max
                        and prev.Close > prev.sma200 and prev.volume20 >= PARAMS["minimum_prior_20d_volume"]):
                    candidates.append((float(prev.rsi2), ticker, prev, today))
        candidates.sort(key=lambda x:(x[0],x[1]))
        for _, ticker, prev, today in candidates:
            if len(positions) >= PARAMS["max_positions"]:
                break
            entry = today.Open*(1+slippage)
            distance = max(prev.Close*.05, prev.atr14*3) if rule.atr_stop else prev.Close*.10
            stop = prev.Close-distance
            if not 0 < stop < entry:
                continue
            risk_per_unit = entry-stop*(1-slippage)+sell_fee(stop*(1-slippage),1)
            reserved = sum(p["risk"] for p in positions.values())
            quantity = max(0, min(capital*PARAMS["position_pct"]/entry, cash*.95/entry,
                                 capital*PARAMS["risk_pct"]/risk_per_unit,
                                 max(0,capital*PARAMS["portfolio_risk_pct"]-reserved)/risk_per_unit))
            if quantity*entry < 1 or capital <= 0:
                continue
            risk = risk_per_unit*quantity
            cash -= quantity*entry
            positions[ticker] = {"entry":entry,"qty":quantity,"stop":stop,"risk":risk,
                                 "date":day,"i":i}
            max_initial_trade_risk = max(max_initial_trade_risk,risk/capital)
            max_initial_portfolio_risk = max(max_initial_portfolio_risk,(reserved+risk)/capital)
        for ticker, pos in list(positions.items()):
            row = arrays[ticker][i]
            if np.isfinite(row.Close):
                last_marks[ticker] = row.Close
            if np.isfinite(row.Low) and row.Low <= pos["stop"]:
                close(ticker,day,min(row.Open,pos["stop"]),"stop",row.Open <= pos["stop"])
        invested = sum(p["qty"]*last_marks.get(t,p["entry"]) for t,p in positions.items())
        equity = cash+invested
        exposures.append(invested/equity if equity>0 else 0)
        curve.append(equity)
    for ticker in list(positions):
        close(ticker,use[-1],last_marks[ticker],"terminal")
    curve[-1] = cash
    result = metrics(curve,trades,use[0],use[-1],exposure=exposures)
    result["max_entry_trade_risk_pct"] = max_initial_trade_risk*100
    result["max_entry_portfolio_risk_pct"] = max_initial_portfolio_risk*100
    result["max_drawdown_sampling"] = "daily closing equity; intraday and overnight shocks can be larger"
    result["annual_returns_pct"] = {}
    series = pd.Series(curve,index=use)
    preceding = PARAMS["capital"]
    for year, block in series.groupby(series.index.year):
        result["annual_returns_pct"][str(year)] = (block.iloc[-1]/preceding-1)*100
        preceding = block.iloc[-1]
    if return_trades:
        result["trade_ledger"] = trades
    return result


def buy_hold(frames,start,end,slippage=.001):
    frame = frames["SPY"].loc[start:end]
    qty = PARAMS["capital"]/(frame.Open.iloc[0]*(1+slippage))
    curve = (frame.Close*qty).tolist()
    price = frame.Close.iloc[-1]*(1-slippage)
    fee = sell_fee(price,qty)
    curve[-1] = price*qty-fee
    trade = {"pnl":curve[-1]-PARAMS["capital"],"fee":fee,"reason":"terminal"}
    return metrics(curve,[trade],frame.index[0],frame.index[-1],exposure=[1]*len(frame))


def self_test():
    # Synthetic prices test gap fills, lagged signals, and risk caps; no vendor prices.
    global UNIVERSE
    old = UNIVERSE
    UNIVERSE = ("SPY",)
    dates = pd.bdate_range("2020-01-01",periods=6)
    frame = pd.DataFrame({"Open":[100,100,110,100,100,100],"High":[101,101,111,101,101,101],
                          "Low":[99,99,109,99,99,99],"Close":[100,100,110,100,100,100],
                          "Volume":1e6,"rsi2":[1,90,90,90,90,90],"sma200":90,
                          "sma5":[200,95,200,200,200,200],"atr14":2,"volume20":1e6},index=dates)
    try:
        one = simulate({"SPY":frame},Rule("test",5,5),str(dates[1].date()),str(dates[-1].date()),return_trades=True)
        trade = one["trade_ledger"][0]
        assert trade["entry_date"] == str(dates[1].date())
        assert trade["exit_date"] == str(dates[2].date()) and trade["exit"] == 110*.999
        assert one["max_entry_trade_risk_pct"] <= .50000001
        assert one["max_entry_portfolio_risk_pct"] <= 2.50000001
        gap = frame.copy()
        gap.loc[dates[1],"sma5"] = 200
        gap.loc[dates[2],["Open","High","Low","Close"]] = [80,81,79,80]
        two = simulate({"SPY":gap},Rule("test",5,5),str(dates[1].date()),str(dates[-1].date()),return_trades=True)
        assert two["trade_ledger"][0]["exit"] == 80*.999
        assert two["gap_stop_exits"] == 1
        # An intraday stop cannot create cash/slots for entries at that same open.
        assert len(two["trade_ledger"]) == 1
        UNIVERSE = ("SPY","A","B","C","D","E","F","G")
        many = simulate({ticker:frame.copy() for ticker in UNIVERSE},Rule("test",5,5),
                        str(dates[1].date()),str(dates[-1].date()),return_trades=True)
        assert len(many["trade_ledger"]) == 5
        assert many["max_entry_portfolio_risk_pct"] <= 2.50000001
        assert abs(many["max_entry_portfolio_risk_pct"]-2.5) < 1e-8
    finally:
        UNIVERSE = old
    print("Synthetic daily simulator checks passed",flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh",action="store_true")
    parser.add_argument("--self-test",action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.refresh:
        acquire()
    self_test()
    frames, manifest = load_data()
    result = {"created_at_utc":datetime.now(timezone.utc).isoformat(),"protocol":FROZEN,
              "source_sha256":digest(__file__),"python_version":sys.version,
              "pandas_version":pd.__version__,"numpy_version":np.__version__,"data":manifest,
              "results":{},"baselines":{},"limitations":[
                  "Current static stock universe has severe survivorship and selection bias; delisted failures are absent.",
                  "Adjusted OHLC approximates reinvested total returns and adjusted units; no exact historical corporate-action/share fee accounting.",
                  "Vendor daily bars do not model intraday execution, liquidity queues, halts, taxes or market impact.",
                  "Historical earnings dates are unavailable and no earnings exclusion is applied.",
                  "Fee rates are conservative fixed research assumptions, not date-specific regulatory reconstruction.",
                  "Historical chronological tests are retrospective; 2024-2026 prices overlap previous research and are not independent prospective data.",
                  "Positions start flat in each partition and terminal liquidation incurs costs; fullsample path is separate.",
                  "No interest earned on idle cash and no benchmark cash opportunity cost.",
                  "Risk limits reserve initial risk; stop gaps can exceed these budgets.",
                  "Maximum drawdown is sampled at daily closing equity; intraday and overnight shocks can be larger.",
                  "This is not the exact current five-minute momentum-plus-swing execution policy."
              ]}
    for partition,(start,end) in PARTITIONS.items():
        rows = {}
        for rule in RULES:
            rows[rule.name] = simulate(frames,rule,start,end,return_trades=partition=="recent")
            m = rows[rule.name]
            print(f"{partition} {rule.name}: return {m['return_pct']:+.2f}%, CAGR {m['cagr_pct']:.2f}%, DD {m['max_drawdown_pct']:.2f}%, {m['trades']} trades",flush=True)
        result["results"][partition] = rows
        result["baselines"][partition] = {"cash":{"return_pct":0,"cagr_pct":0,"max_drawdown_pct":0},
                                          "SPY_buy_hold":buy_hold(frames,start,end)}
    ranked = sorted(RULES,key=lambda r:(-result["results"]["train"][r.name]["return_pct"],r.name))
    selected = ranked[0]
    result["selected_on_train_only"] = selected.name
    result["train_ranking"] = [r.name for r in ranked]
    result["selected_25bps_stress"] = {part:simulate(frames,selected,start,end,slippage=.0025)
                                       for part,(start,end) in PARTITIONS.items()}
    path = ROOT / "reports" / f"daily-stocks-{STAMP}.json"
    write_json(path,result)
    print(f"Train-selected: {selected.name}; saved {path}",flush=True)


if __name__ == "__main__":
    main()
