#!/usr/bin/env python3
"""Run a dedicated, durable Alpaca PAPER ETF sleeve; never accepts a live host.

The sleeve follows one strategy: `monthly_rotation` (momentum ranking) or
`income` (fixed-weight income ETFs). `plan` previews without orders. `once`
executes at most one IOC intent. `run` continuously reconciles and executes.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
from zoneinfo import ZoneInfo

import config
from src.distributions import read_distributions, trailing_rates
from src.market_monitor import MarketMonitor
from src.news_pulse import NewsPulse
from src.rotation_data import get_rotation_closes
from src.rotation_execution import PaperAlpacaREST, RebalancePlan, RotationExecutor
from src.news_context import NewsContextProvider
from src.social_pulse import SocialPulse
from src.strategies import (
    INCOME_UNIVERSE, ROTATION_UNIVERSE, TACTICAL_FUNDS, TACTICAL_UNIVERSE,
    income_target_weights, monthly_rotation_targets, tactical_target_weights,
)


ET = ZoneInfo("America/New_York")
STRATEGIES = ("monthly_rotation", "income", "tactical")


@dataclass(frozen=True)
class RuntimeSettings:
    months: int = 6
    top_n: int = 3
    position_cap: float = 1 / 3
    capital: float = 10_000.0
    price_buffer: float = .01
    strategy: str = "monthly_rotation"
    income_profile: str = "steady"
    tactical_leverage: int = 2
    tactical_short: bool = False

    def __post_init__(self):
        if self.strategy not in STRATEGIES:
            raise ValueError(f"Unknown sleeve strategy {self.strategy!r}")
        if self.strategy == "tactical":
            if self.tactical_leverage not in TACTICAL_FUNDS or not isinstance(self.tactical_short, bool):
                raise ValueError("Tactical leverage must be 2 or 3")
            object.__setattr__(self, "position_cap", 1.0)  # one fund can be the whole sleeve
        elif self.strategy == "income":
            # The cap of a fixed-weight sleeve is simply its largest weight.
            object.__setattr__(self, "position_cap", max(income_target_weights(self.income_profile).values()))
        elif self.months not in (6, 12) or self.top_n not in (1, 3):
            raise ValueError("Only the four researched monthly rotation profiles are supported")
        if (not math.isfinite(self.position_cap) or not 0 < self.position_cap <= 1
                or not math.isfinite(self.capital) or self.capital <= 0
                or not 0 < self.price_buffer <= .05):
            raise ValueError("Invalid unlevered sleeve allocation or price buffer")

    @property
    def universe(self):
        return {"income": INCOME_UNIVERSE, "tactical": TACTICAL_UNIVERSE}.get(self.strategy, ROTATION_UNIVERSE)

    @property
    def tactical_name(self) -> str:
        return f"{self.tactical_leverage}x" + ("-short" if self.tactical_short else "")

    def profile(self) -> dict:
        """The persisted identity of this sleeve's rules."""
        if self.strategy == "tactical":
            return {"strategy": "tactical", "tactical": self.tactical_name, "capital": self.capital,
                    "price_buffer": self.price_buffer, "universe": list(TACTICAL_UNIVERSE),
                    "execution": "Alpaca paper whole-share IOC limits; leveraged funds, no margin; weekly regime check"}
        if self.strategy == "income":
            return {"strategy": "income", "income_profile": self.income_profile,
                    "weights": income_target_weights(self.income_profile), "capital": self.capital,
                    "price_buffer": self.price_buffer, "universe": list(INCOME_UNIVERSE),
                    "execution": "Alpaca paper whole-share IOC limits; no leverage; monthly rebalance"}
        # Unchanged from the 2026-10-12 release so existing books keep matching.
        return {"months": self.months, "top_n": self.top_n, "position_cap": self.position_cap,
                "capital": self.capital, "price_buffer": self.price_buffer,
                "universe": list(ROTATION_UNIVERSE),
                "execution": "Alpaca paper whole-share IOC limits; no leverage; monthly exits"}


def _selector(profile: dict) -> tuple:
    """Choosing another strategy or income profile is a deliberate switch."""
    return profile.get("strategy", "monthly_rotation"), profile.get("income_profile"), profile.get("tactical")


def strategy_switch_pending(profile_path: Path, settings: RuntimeSettings) -> bool:
    """True when the book on disk was frozen under a different strategy."""
    try:
        return _selector(json.loads(Path(profile_path).read_text(encoding="utf-8"))) != _selector(settings.profile())
    except (OSError, ValueError, AttributeError):
        return False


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
                 *, data_reader=get_rotation_closes, news_provider=None,
                 distribution_reader=None, withholding_pct=0.0, monitor=None):
        self.executor, self.settings = executor, settings
        self.signal_cache, self.data_reader = Path(signal_cache), data_reader
        self.news_provider = news_provider
        self.news_context = None
        self.distribution_reader = distribution_reader
        self.withholding_pct = withholding_pct
        self.monitor, self.market = monitor, None
        self._rates, self._accrue_after, self._income_error = {}, None, None
        self._last_event = None
        self.heartbeat = Path(str(executor.db_path) + ".status.json")
        self.profile_path = Path(str(executor.db_path) + ".profile.json")
        self.events_path = Path(str(executor.db_path) + ".events.jsonl")

    def _freeze_profile(self):
        profile = self.settings.profile()
        if self.profile_path.exists():
            saved = json.loads(self.profile_path.read_text(encoding="utf-8"))
            if saved == profile:
                return
            if _selector(saved) == _selector(profile):
                raise ValueError("Runtime profile changed on an existing sleeve; preserve its book and review before switching")
            # A different STOCK_STRATEGY or INCOME_PROFILE is an explicit
            # operator decision. Keep the old rules beside the book; the next
            # plan rebalances the same holdings and cash into the new ones.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            archive = self.profile_path.with_name(self.profile_path.name + f".{stamp}.bak")
            os.replace(self.profile_path, archive)
            _write_json(self.profile_path, profile)
            return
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

    def _accrue(self, now: datetime):
        """Credit published distributions once a day. A feed failure never blocks trading."""
        if self.distribution_reader is None or (self._accrue_after and now < self._accrue_after):
            return
        today = now.astimezone(ET).date()
        try:
            book = self.executor.status(refresh=False)
            held = {order["symbol"] for order in book["orders"] if order["filled_qty"] > 0}
            history = self.distribution_reader(sorted(held | set(self.settings.universe)), today=today)
            events = [(symbol, ex_date, rate) for symbol, rows in history.items() for ex_date, rate in rows]
            self.executor.credit_distributions(events, withholding_pct=self.withholding_pct, today=today)
            self._rates, self._income_error = trailing_rates(history, today=today), None
            tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=ET)
            self._accrue_after = tomorrow.astimezone(timezone.utc)
        except Exception as exc:
            self._income_error = f"Distribution data unavailable ({type(exc).__name__})"
            self._accrue_after = now + timedelta(hours=1)

    def _income(self, report: dict):
        """Income actually credited plus a run-rate from the last twelve months of payments."""
        received = report.get("distributions")
        if not isinstance(received, dict):
            return None
        holdings = report.get("holdings") or {}
        projected = sum(holding["qty"] * self._rates.get(symbol, {}).get("per_share_12m", 0.0)
                        for symbol, holding in holdings.items())
        equity = report.get("strategy_equity")
        return {"received_gross": received["gross"], "withheld": received["withheld"],
                "received_net": received["net"], "payments": received["count"], "last": received["last"],
                "projected_annual": projected, "projected_monthly": projected / 12,
                "projected_yield_pct": projected / equity * 100 if equity else None,
                "withholding_pct": self.withholding_pct, "rates": self._rates,
                "source": "simulated from published rates; Alpaca paper accounts pay no dividends",
                "error": self._income_error}

    def _journal(self, heartbeat: dict):
        """Keep state changes on disk; a weekend heartbeat must not erase Friday's error."""
        event = (heartbeat["state"], heartbeat["error"])
        recent = []
        try:
            lines = self.events_path.read_text(encoding="utf-8").splitlines()[-200:]
            recent = [json.loads(line) for line in lines if line.strip()]
        except (OSError, ValueError):
            pass
        if self._last_event is None and recent:
            self._last_event = (recent[-1].get("state"), recent[-1].get("error"))
        if event != self._last_event:
            entry = {"at": heartbeat["observed_at_utc"], "state": event[0], "error": event[1]}
            try:
                self.events_path.parent.mkdir(parents=True, exist_ok=True)
                if len(recent) >= 200:  # bounded file: rewrite the newest entries
                    self.events_path.write_text("".join(json.dumps(row) + "\n" for row in recent[-100:]), encoding="utf-8")
                with self.events_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
            except OSError:
                pass
            recent.append(entry)
            self._last_event = event
        return recent[-12:]

    def _publish(self, report: dict, now: datetime, selection: dict | None = None):
        if selection is None and self.heartbeat.exists():
            try:
                previous = json.loads(self.heartbeat.read_text(encoding="utf-8"))
                candidate = previous.get("selection")
                if (isinstance(candidate, dict)
                        and candidate.get("period", candidate.get("execution_month")) == self._period(now)
                        and candidate.get("strategy", "monthly_rotation") == self.settings.strategy):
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
            "news": self.news_context, "income": self._income(report), "market": self.market,
        }
        heartbeat["recent_events"] = self._journal(heartbeat)
        _write_json(self.heartbeat, heartbeat)
        return {**report, "runtime": heartbeat}

    def _decide(self, now: datetime) -> dict:
        """Return this month's selection: target weights, or why none is available."""
        today = now.astimezone(ET).date()
        month = today.strftime("%Y-%m")
        if self.settings.strategy == "tactical":
            market = self.market or {}
            selection = {"strategy": "tactical", "profile": self.settings.tactical_name, "execution_month": month,
                         "period": self._period(now), "signal_date": market.get("week_ending"), "momentum": {},
                         "ready": bool(market.get("available")), "target_weights": {},
                         "reason": "" if market.get("available") else
                                   "Market signals unavailable: " + str(market.get("error") or "no monitor")}
            if selection["ready"]:
                regime = {"trend_up": market["trend_up"], "stress": market["stress"],
                          "inflation": bool(market["inflation"]["active"])}
                selection["regime"] = regime
                selection["target_weights"] = tactical_target_weights(
                    **regime, leverage=self.settings.tactical_leverage, allow_short=self.settings.tactical_short)
            return selection
        if self.settings.strategy == "income":
            weights = income_target_weights(self.settings.income_profile)
            selection = {"strategy": "income", "profile": self.settings.income_profile, "period": month,
                         "execution_month": month, "signal_date": today.replace(day=1).isoformat(),
                         "ready": True, "reason": "", "momentum": {}, "target_weights": weights}
            return selection
        closes = self.data_reader(today, self.signal_cache)
        decision = monthly_rotation_targets(closes, today, self.settings.months, self.settings.top_n)
        selection = {"strategy": "monthly_rotation", "execution_month": month, "period": month,
                     "signal_date": str(decision.signal_date),
                     "ready": decision.ready, "reason": decision.reason,
                     "momentum": decision.momentum,
                     "target_weights": {symbol: min(weight, self.settings.position_cap)
                                        for symbol, weight in decision.target_weights.items()}}
        return selection

    def _period(self, now: datetime) -> str:
        """Decision period: an ISO week for the tactical sleeve, otherwise a month."""
        today = now.astimezone(ET).date()
        if self.settings.strategy == "tactical":
            year, week, _ = today.isocalendar()
            return f"{year}-W{week:02d}"
        return today.strftime("%Y-%m")

    def _base_key(self, now: datetime) -> str:
        month = now.astimezone(ET).strftime("%Y-%m")
        if self.settings.strategy == "tactical":
            return f"tactical:{self.settings.tactical_name}:{self._period(now)}"
        if self.settings.strategy == "income":
            return f"income:{self.settings.income_profile}:{month}"
        return f"rotation:{self.settings.months}m:top{self.settings.top_n}:{month}"

    def cycle(self, *, execute: bool, now: datetime | None = None):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("Runtime clock requires a timezone")
        self._freeze_profile()
        self._accrue(now)
        report = self.executor.status(refresh=True)
        snapshot = report.get("snapshot")
        if not snapshot or not snapshot.get("available"):
            return self._publish(report, now)
        # Feed failures must pause buys while allowing fill recovery and sells.
        self.news_context = {"available": False, "allow_buys": False,
                             "state": "unavailable", "reason": "News provider unavailable"}
        if self.news_provider is not None:
            try:
                context = self.news_provider.get_context(list(self.settings.universe), now=now)
                if isinstance(context, dict):
                    self.news_context = context
            except Exception:
                pass
        allow_buys = self.news_context.get("available") is True and self.news_context.get("allow_buys") is True
        if self.monitor is not None:
            try:
                self.market = self.monitor.read(now, self.news_context.get("headlines") or ())
            except Exception as exc:  # the monitor informs; it must never stop order recovery
                self.market = {"available": False, "error": f"Market monitor failed ({type(exc).__name__})"}
        # An ownership, cost-basis or order conflict seen right now must never
        # turn into a new trade plan, whatever the stored plan says.
        if report.get("blocked_now"):
            return self._publish(report, now)
        base = self._base_key(now)
        existing = report.get("plan")
        key = base
        if existing and (existing["decision_key"] == base or existing["decision_key"].startswith(base + ":r")):
            if execute:
                report = self.executor.step(allow_buys=allow_buys)
            if not execute or report.get("state") != "waiting_price":
                return self._publish(report, now)
            # The market moved beyond this plan's frozen purchase ceilings.
            # Re-plan from current prices and confirmed holdings instead of
            # waiting for the price to come back; cash limits still apply.
            revision = re.search(r":r(\d+)$", existing["decision_key"])
            key = f"{base}:r{int(revision.group(1)) + 1 if revision else 2}"
        elif any(not order["terminal"] for order in report.get("orders", [])):
            report = {**report, "state": "blocked",
                      "error": "An earlier unfinished rebalance still has an unresolved order"}
            return self._publish(report, now)
        selection = self._decide(now)
        if not selection["ready"]:
            report = {**report, "state": "blocked", "error": selection["reason"]}
            return self._publish(report, now, selection)
        holdings = report.get("holdings") or {}
        if (self.settings.strategy == "tactical" and key == base and report.get("state") == "complete"
                and set(holdings) == set(selection["target_weights"])):
            # Same regime as the allocation already held: nothing to trade.
            return self._publish(report, now, selection)
        equity = report.get("strategy_equity")
        if equity is None or not math.isfinite(equity) or equity <= 0:
            return self._publish({**report, "state": "blocked", "error": "Sleeve equity is unavailable"}, now, selection)
        selection["target_notional"] = {symbol: equity * weight for symbol, weight in selection["target_weights"].items()}
        if not snapshot["clock"]["is_open"]:
            return self._publish({**report, "state": "waiting_market", "error": None}, now, selection)
        universe = self.settings.universe
        targets = {symbol: 0 for symbol in universe}
        ceilings, quotes, sources = {}, {}, {}
        for symbol in sorted(set(selection["target_weights"]) | set(holdings)):
            # `now` is when this cycle began; news and the market monitor can
            # take many seconds after it, so each price is judged on arrival.
            bid, ask, sources[symbol] = self.executor.reference(symbol)
            quotes[symbol] = (bid, ask)
        selection["price_sources"] = sources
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
        plan = RebalancePlan(key, selection["signal_date"], targets, ceilings, budget, assets=universe)
        selection["whole_share_plan"] = plan.as_dict()
        if execute:
            report = self.executor.step(plan, allow_buys=allow_buys)
        return self._publish(report, now, selection)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "status", "once", "run"))
    parser.add_argument("--strategy", choices=STRATEGIES,
                        default=config.STOCK_STRATEGY if config.STOCK_STRATEGY in STRATEGIES else "monthly_rotation")
    parser.add_argument("--income-profile", default=config.INCOME_PROFILE)
    parser.add_argument("--state-db", default=config.ROTATION_DB_PATH, type=Path)
    parser.add_argument("--signal-cache", default=config.ROTATION_SIGNAL_CACHE, type=Path)
    parser.add_argument("--months", choices=(6, 12), type=int, default=config.ROTATION_LOOKBACK_MONTHS)
    parser.add_argument("--top-n", choices=(1, 3), type=int, default=config.ROTATION_TOP_N)
    parser.add_argument("--position-cap", type=float, default=config.ROTATION_POSITION_CAP)
    args = parser.parse_args(argv)
    try:
        if config.BROKER != "alpaca" or not config.ENABLE_STOCKS or config.ENABLE_CRYPTO:
            raise ValueError("The ETF sleeve requires BROKER=alpaca and a stock-only instance")
        if config.LEVERAGE != 1:
            raise ValueError("The ETF sleeve is unlevered; LEVERAGE must equal 1")
        settings = RuntimeSettings(args.months, args.top_n, args.position_cap, config.STARTING_CAPITAL,
                                   strategy=args.strategy, income_profile=args.income_profile,
                                   tactical_leverage=config.TACTICAL_LEVERAGE, tactical_short=config.TACTICAL_SHORT)
        broker = PaperAlpacaREST(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY, config.ALPACA_BASE_URL)
        switching = strategy_switch_pending(Path(str(Path(args.state_db).resolve()) + ".profile.json"), settings)
        executor = RotationExecutor(args.state_db, broker, initial_capital=settings.capital,
                                    position_cap_pct=settings.position_cap, universe=settings.universe,
                                    allow_cap_change=switching)
        news = NewsContextProvider(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY,
                                   cache_dir=args.state_db.parent / "news")
        social = SocialPulse(args.state_db.parent / "social", reddit_id=config.REDDIT_CLIENT_ID,
                             reddit_secret=config.REDDIT_CLIENT_SECRET, user_agent=config.REDDIT_USER_AGENT,
                             subreddits=config.SOCIAL_SUBREDDITS) if config.SOCIAL_PULSE else None
        runtime = PaperRotationRuntime(executor, settings, args.signal_cache, news_provider=news,
                                       distribution_reader=read_distributions,
                                       withholding_pct=config.INCOME_WITHHOLDING_PCT,
                                       monitor=MarketMonitor(pulse=NewsPulse(), social=social))
        if args.command == "status":
            print(json.dumps(executor.status(refresh=True), allow_nan=False, default=str))
            return 0
        while True:
            try:
                report = runtime.cycle(execute=args.command in ("once", "run"))
                # The heartbeat file holds the detail; the log keeps one line per cycle.
                print(json.dumps({key: report.get(key) for key in
                                  ("state", "error", "strategy_cash", "strategy_equity", "holdings")},
                                 allow_nan=False, default=str), flush=True)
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
