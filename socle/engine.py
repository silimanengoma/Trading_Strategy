"""Moteur : applique le financement, fait tourner les stratégies, persiste l'état."""
from __future__ import annotations

import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from .portfolio import LiveBroker, PaperBroker, Sleeve
from .strategies import build_strategies

HIST_KEEP = 300


def all_bases(cfg: dict) -> list[str]:
    bases = set()
    if cfg["funding_carry"]["enabled"]:
        bases |= set(cfg["funding_carry"]["symbols"])
    if cfg["basis"]["enabled"]:
        bases |= set(cfg["basis"]["symbols"])
    if cfg["rebalance"]["enabled"]:
        bases |= {a for a in cfg["rebalance"]["targets"] if a != "USDT"}
    return sorted(bases)


def fmt_ts(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


class Engine:
    def __init__(self, cfg: dict, state_dir: str | Path | None = None, persist: bool = True):
        self.cfg = cfg
        self.dir = Path(state_dir or cfg["general"]["state_dir"])
        self.persist = persist
        self.strategies = build_strategies(cfg)
        self.trade_log: list[dict] = []
        self.equity_rows: list[dict] = []
        if cfg["general"]["mode"] == "live":
            self.broker = LiveBroker(cfg, self.trade_log)  # lève une erreur si un verrou est fermé
        else:
            self.broker = PaperBroker(cfg["fees"], self.trade_log)
        self.state = self._load()

    # --- état -------------------------------------------------------------
    def _new_state(self) -> dict:
        cap = float(self.cfg["general"]["capital_usdt"])
        sleeves = {s.name: Sleeve(s.name, cap * self.cfg[s.name]["allocation"]).to_dict()
                   for s in self.strategies}
        used = sum(v["cash"] for v in sleeves.values())
        return {"mode": self.cfg["general"]["mode"], "start_capital": cap, "reserve_usdt": cap - used,
                "sleeves": sleeves, "last_funding_ts": {}, "funding_hist": {}, "started_at": None,
                "last_run": None}

    def _load(self) -> dict:
        p = self.dir / "portfolio.json"
        if self.persist and p.exists():
            st = json.loads(p.read_text())
            for s in self.strategies:  # stratégie activée après coup
                if s.name not in st["sleeves"]:
                    st["sleeves"][s.name] = Sleeve(s.name, 0.0).to_dict()
            return st
        return self._new_state()

    def save(self) -> None:
        if not self.persist:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "portfolio.json").write_text(json.dumps(self.state, indent=2))
        for name, rows in (("trades.csv", self.trade_log), ("equity.csv", self.equity_rows)):
            if not rows:
                continue
            path = self.dir / name
            new = not path.exists()
            with open(path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                if new:
                    w.writeheader()
                w.writerows(rows)
        self.trade_log.clear()
        self.equity_rows.clear()

    # --- boucle -----------------------------------------------------------
    def step(self, market) -> list[str]:
        st = self.state
        snap = market.snapshot()
        sleeves = {k: Sleeve.from_dict(v) for k, v in st["sleeves"].items()}
        notes: list[str] = []
        if st["started_at"] is None:
            st["started_at"] = snap.ts
        for b in all_bases(self.cfg):
            hist = st["funding_hist"].setdefault(b, [])
            last = st["last_funding_ts"].get(b)
            if last is None:  # premier lancement : on amorce l'historique sans encaisser
                hist[:] = market.funding_history(b, self.cfg["funding_carry"]["lookback_periods"])
                st["last_funding_ts"][b] = snap.ts
                continue
            for ev in market.funding_events(b, last):
                mark = ev.mark if not math.isnan(ev.mark) else snap.perp_mark[b]
                for sl in sleeves.values():
                    p = sl.perps.get(b)
                    if p and p["qty"]:
                        pay = -p["qty"] * mark * ev.rate  # short + taux positif => on reçoit
                        sl.cash += pay
                        sl.funding_received += pay
                hist.append(ev.rate)
                st["last_funding_ts"][b] = max(st["last_funding_ts"][b], ev.ts)
            del hist[:-HIST_KEEP]
        for strat in self.strategies:
            sl = sleeves[strat.name]
            for n in strat.step(snap, sl, self.broker, st["funding_hist"], st["start_capital"]):
                notes.append(f"[{strat.name}] {n}")
        st["sleeves"] = {k: v.to_dict() for k, v in sleeves.items()}
        st["last_run"] = snap.ts
        row = {"ts": snap.ts, "date": fmt_ts(snap.ts)}
        total = st["reserve_usdt"]
        for k, sl in sleeves.items():
            row[k] = round(sl.equity(snap), 4)
            total += row[k]
        row["total"] = round(total, 4)
        self.equity_rows.append(row)
        self.last_snapshot = snap
        return notes

    def summary(self, snap=None) -> dict:
        snap = snap or self.last_snapshot
        out = {"total": self.state["reserve_usdt"], "sleeves": {}}
        for k, v in self.state["sleeves"].items():
            sl = Sleeve.from_dict(v)
            eq = sl.equity(snap)
            out["total"] += eq
            out["sleeves"][k] = {"equity": eq, "funding": sl.funding_received, "fees": sl.fees_paid,
                                 "trades": sl.trades, "spot": sl.spot, "perps": sl.perps,
                                 "futures": sl.futures}
        out["pnl"] = out["total"] - self.state["start_capital"]
        return out
