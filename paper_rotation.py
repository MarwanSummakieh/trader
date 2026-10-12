#!/usr/bin/env python3
"""Run a dedicated, durable Alpaca PAPER ETF sleeve; never accepts a live host.

`plan` previews selection without orders. `once` executes at most one IOC
intent. `run` continuously reconciles and executes the monthly allocation.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import time
from zoneinfo import ZoneInfo

import config
from src.rotation_data import get_rotation_closes
from src.rotation_execution import PaperAlpacaREST, RebalancePlan, RotationExecutor
from src.news_context import NewsContextProvider
from src.strategies import ROTATION_UNIVERSE, monthly_rotation_targets


ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class RuntimeSettings:
    months: int = 6
    top_n: int = 3
    position_cap: float = 1 / 3
    capital: float = 10_000.0
    price_buffer: float = .01

    def __post_init__(self):
        if self.months not in (6, 12) or self.top_n not in (1, 3):
            raise ValueError("Only the four researched monthly rotation profiles are supported")
        if (not math.isfinite(self.position_cap) or not 0 < self.position_cap <= 1
                or not math.isfinite(self.capital) or self.capital <= 0
                or not 0 < self.price_buffer <= .05):
            raise ValueError("Invalid unlevered sleeve allocation or price buffer")


def _write_json(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class PaperRotationRuntime:
    def __init__(self, executor, settings: RuntimeSettings, signal_cache: Path,
                 *, data_reader=get_rotation_closes, news_provider=None):
        self.executor, self.settings = executor, settings
        self.signal_cache, self.data_reader = Path(signal_cache), data_reader
        self.news_provider = news_provider
        self.news_context = None
        self.heartbeat = Path(str(executor.db_path) + ".status.json")
        self.profile_path = Path(str(executor.db_path) + ".profile.json")

    def _freeze_profile(self):
        profile = {**asdict(self.settings), "universe": list(ROTATION_UNIVERSE),
                   "execution": "Alpaca paper whole-share IOC limits; no leverage; monthly exits"}
        if self.profile_path.exists():
            if json.loads(self.profile_path.read_text(encoding="utf-8")) != profile:
                raise ValueError("Runtime profile changed on an existing sleeve; preserve its book and review before switching")
        else:
            # No orders are possible until the account/ownership checks in the
            # executor have passed. A persisted profile prevents silent tuning.
            self.profile_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with self.profile_path.open("x", encoding="utf-8") as handle:
                    json.dump(profile, handle, indent=2, allow_nan=False)
                    handle.write("\n")
            except FileExistsError:
                if json.loads(self.profile_path.read_text(encoding="utf-8")) != profile:
                    raise ValueError("Another runtime initialized a different sleeve profile")

    def _publish(self, report: dict, now: datetime, selection: dict | None = None):
        if selection is None and self.heartbeat.exists():
            try:
                previous = json.loads(self.heartbeat.read_text(encoding="utf-8"))
                candidate = previous.get("selection")
                if (isinstance(candidate, dict)
                        and candidate.get("execution_month") == now.astimezone(ET).strftime("%Y-%m")):
                    selection = candidate
            except (OSError, ValueError, TypeError):
                pass
        heartbeat = {
            "observed_at_utc": now.astimezone(timezone.utc).isoformat(),
            "paper_execution_mode": True, "version": config.VERSION,
            "state": report.get("state"), "error": report.get("error"),
            "profile": asdict(self.settings), "selection": selection,
            "plan": report.get("plan"), "strategy_cash": report.get("strategy_cash"),
            "strategy_equity": report.get("strategy_equity"),
            "news": self.news_context,
        }
        _write_json(self.heartbeat, heartbeat)
        return {**report, "runtime": heartbeat}

    def cycle(self, *, execute: bool, now: datetime | None = None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("Runtime clock requires a timezone")
        self._freeze_profile()
        report = self.executor.status(refresh=True)
        snapshot = report.get("snapshot")
        if not snapshot or not snapshot.get("available"):
            return self._publish(report, now)
        # Feed failures must pause buys while allowing fill recovery and sells.
        self.news_context = {"available": False, "allow_buys": False,
                             "state": "unavailable", "reason": "News provider unavailable"}
        if self.news_provider is not None:
            try:
                context = self.news_provider.get_context(list(ROTATION_UNIVERSE), now=now)
                if isinstance(context, dict):
                    self.news_context = context
            except Exception:
                pass
        allow_buys = self.news_context.get("available") is True and self.news_context.get("allow_buys") is True
        month = now.astimezone(ET).strftime("%Y-%m")
        key = f"rotation:{self.settings.months}m:top{self.settings.top_n}:{month}"
        existing = report.get("plan")
        if existing and existing["decision_key"] == key:
            if execute:
                report = self.executor.step(allow_buys=allow_buys)
            return self._publish(report, now)
        if existing and report.get("state") != "complete":
            report = {**report, "state": "blocked",
                      "error": "Prior month's unfinished rebalance requires review before new allocation"}
            return self._publish(report, now)
        # A fresh snapshot may report an ownership/cost-basis/order conflict.
        # Do not turn that into a new trade plan even if data are available.
        if report.get("state") == "blocked":
            return self._publish(report, now)
        closes = self.data_reader(now.astimezone(ET).date(), self.signal_cache)
        decision = monthly_rotation_targets(closes, now.astimezone(ET).date(),
                                            self.settings.months, self.settings.top_n)
        selection = {"execution_month": month, "signal_date": str(decision.signal_date),
                     "ready": decision.ready, "reason": decision.reason,
                     "momentum": decision.momentum,
                     "target_weights": {symbol: min(weight, self.settings.position_cap)
                                        for symbol, weight in decision.target_weights.items()}}
        if not decision.ready:
            report = {**report, "state": "blocked", "error": decision.reason}
            return self._publish(report, now, selection)
        equity = report.get("strategy_equity")
        if equity is None or not math.isfinite(equity) or equity <= 0:
            return self._publish({**report, "state": "blocked", "error": "Sleeve equity is unavailable"}, now, selection)
        selection["target_notional"] = {symbol: equity * weight for symbol, weight in selection["target_weights"].items()}
        if not snapshot["clock"]["is_open"]:
            return self._publish({**report, "state": "waiting_market", "error": None}, now, selection)
        targets = {symbol: 0 for symbol in ROTATION_UNIVERSE}
        ceilings, quotes = {}, {}
        holdings = report.get("holdings") or {}
        for symbol in sorted(set(selection["target_weights"]) | set(holdings)):
            quote = self.executor.broker.latest_quote(symbol)
            stamp = datetime.fromisoformat(str(quote["timestamp"]).replace("Z", "+00:00"))
            ask, bid = float(quote["ask"]), float(quote["bid"])
            age = (now.astimezone(timezone.utc) - stamp).total_seconds() if stamp.tzinfo is not None else float("inf")
            if (not 0 <= age <= 90 or not math.isfinite(ask)
                    or not math.isfinite(bid) or bid <= 0 or ask < bid or (ask - bid) / ask > .02):
                raise ValueError(f"Fresh, valid broker quote is required: {symbol}")
            quotes[symbol] = (bid, ask)
        # Size turnover against conservatively liquidated equity. Marked equity
        # alone can oversubscribe the next allocation after sell spreads/fees.
        # Retained shares are valued on the same conservative basis, so keeping
        # them cannot create more purchasing power than selling and rebuying.
        liquidation_budget = float(report["strategy_cash"])
        for symbol, holding in holdings.items():
            bid, _ = quotes[symbol]
            floor_price = math.floor((bid * (1 - self.executor.limit_buffer_pct) - .01) * 100) / 100
            if floor_price <= 0:
                raise ValueError(f"Invalid conservative liquidation price: {symbol}")
            qty = float(holding["qty"])
            liquidation_budget += qty * floor_price - self.executor.estimate_sell_fee(floor_price, qty) - .01
        budget = min(equity, liquidation_budget)
        if not math.isfinite(budget) or budget <= 0:
            raise ValueError("Positive confirmed liquidation budget is required")
        selection["allocation_budget"] = budget
        selection["target_notional"] = {symbol: budget * weight for symbol, weight in selection["target_weights"].items()}
        for symbol, weight in selection["target_weights"].items():
            _, ask = quotes[symbol]
            ceiling = math.ceil(ask * (1 + self.settings.price_buffer) * 100) / 100
            targets[symbol] = math.floor(budget * weight / ceiling)
            ceilings[symbol] = ceiling
        plan = RebalancePlan(key, decision.signal_date, targets, ceilings, budget)
        selection["whole_share_plan"] = plan.as_dict()
        if execute:
            report = self.executor.step(plan, allow_buys=allow_buys)
        return self._publish(report, now, selection)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "status", "once", "run"))
    parser.add_argument("--state-db", default=config.ROTATION_DB_PATH, type=Path)
    parser.add_argument("--signal-cache", default=config.ROTATION_SIGNAL_CACHE, type=Path)
    parser.add_argument("--months", choices=(6, 12), type=int, default=config.ROTATION_LOOKBACK_MONTHS)
    parser.add_argument("--top-n", choices=(1, 3), type=int, default=config.ROTATION_TOP_N)
    parser.add_argument("--position-cap", type=float, default=config.ROTATION_POSITION_CAP)
    args = parser.parse_args(argv)
    try:
        if config.BROKER != "alpaca" or not config.ENABLE_STOCKS or config.ENABLE_CRYPTO:
            raise ValueError("Rotation requires BROKER=alpaca and a stock-only instance")
        if config.LEVERAGE != 1:
            raise ValueError("Rotation is unlevered; LEVERAGE must equal 1")
        settings = RuntimeSettings(args.months, args.top_n, args.position_cap, config.STARTING_CAPITAL)
        broker = PaperAlpacaREST(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY, config.ALPACA_BASE_URL)
        executor = RotationExecutor(args.state_db, broker, initial_capital=settings.capital,
                                    position_cap_pct=settings.position_cap)
        news = NewsContextProvider(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY,
                                   cache_dir=args.state_db.parent / "news")
        runtime = PaperRotationRuntime(executor, settings, args.signal_cache, news_provider=news)
        if args.command == "status":
            print(json.dumps(executor.status(refresh=True), allow_nan=False, default=str))
            return 0
        while True:
            try:
                report = runtime.cycle(execute=args.command in ("once", "run"))
                print(json.dumps(report, allow_nan=False, default=str), flush=True)
                if args.command != "run":
                    return 1 if report.get("state") == "blocked" else 0
            except Exception as exc:
                failure = {"state": "blocked", "error": str(exc), "mode": "paper"}
                runtime._publish(failure, datetime.now(timezone.utc))
                print(json.dumps(failure), flush=True)
                if args.command != "run":
                    return 1
            time.sleep(max(5, config.ROTATION_POLL_SECONDS))
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({"state": "blocked", "error": str(exc)}), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
