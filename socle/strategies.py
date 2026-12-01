"""Les trois stratégies du socle. Chacune agit sur sa propre poche (Sleeve)."""
from __future__ import annotations

from statistics import mean

from .market import FUNDING_PERIODS_PER_YEAR, Snapshot
from .portfolio import PaperBroker, Sleeve

DAY_MS = 86_400_000


class FundingCarry:
    """Long spot + short perpétuel de même quantité : on encaisse le financement."""

    name = "funding_carry"

    def __init__(self, cfg: dict):
        self.c = cfg["funding_carry"]

    def signal_apr(self, hist: list[float]) -> float | None:
        n = self.c["lookback_periods"]
        if len(hist) < n:
            return None
        return mean(hist[-n:]) * FUNDING_PERIODS_PER_YEAR

    def step(self, snap: Snapshot, sl: Sleeve, broker: PaperBroker, funding_hist: dict, start_equity: float):
        bases = self.c["symbols"]
        lev = self.c["perp_leverage"]
        notional_frac = lev / (1 + lev)  # part de la poche en spot (le reste sert de marge au short)
        notes = []
        for b in bases:
            apr = self.signal_apr(funding_hist.get(b, []))
            in_pos = b in sl.perps
            if apr is None:
                continue
            if not in_pos and apr > self.c["entry_apr"]:
                budget = sl.equity(snap) / len(bases) * notional_frac
                budget = min(budget, sl.cash * 0.98)  # ne jamais dépasser le cash dispo
                qty = budget / snap.spot[b]
                broker.trade(sl, "spot", b, qty, snap.spot[b], snap.ts, reason=f"entrée carry apr={apr:.1%}")
                broker.trade(sl, "perp", b, -qty, snap.perp_mark[b], snap.ts, reason="entrée carry (hedge)")
                notes.append(f"{b}: entrée (financement {apr:.1%}/an)")
            elif in_pos and apr < self.c["exit_apr"]:
                self._close(sl, broker, snap, b, f"sortie carry apr={apr:.1%}")
                notes.append(f"{b}: sortie (financement {apr:.1%}/an)")
            elif in_pos:
                p = sl.perps[b]
                margin = abs(p["qty"]) * p["entry"] / lev
                pnl = p["qty"] * (snap.perp_mark[b] - p["entry"])  # < 0 quand le short perd
                if -pnl > margin * self.c["margin_rebalance"]:
                    qty = abs(p["qty"])
                    self._close(sl, broker, snap, b, "recalage de marge")
                    qty = min(qty, sl.equity(snap) / len(bases) * notional_frac / snap.spot[b])
                    broker.trade(sl, "spot", b, qty, snap.spot[b], snap.ts, reason="recalage de marge")
                    broker.trade(sl, "perp", b, -qty, snap.perp_mark[b], snap.ts, reason="recalage de marge")
                    notes.append(f"{b}: recalage de la marge du short")
        return notes

    def _close(self, sl, broker, snap, b, reason):
        broker.trade(sl, "perp", b, -sl.perps[b]["qty"], snap.perp_mark[b], snap.ts, reason=reason)
        if sl.spot.get(b):
            broker.trade(sl, "spot", b, -sl.spot[b], snap.spot[b], snap.ts, reason=reason)


class BasisTrade:
    """Long spot + short future trimestriel plus cher, tenu jusqu'à l'échéance."""

    name = "basis"

    def __init__(self, cfg: dict):
        self.c = cfg["basis"]
        self.fees = cfg["fees"]

    def round_trip_cost(self) -> float:
        f = self.fees
        return 2 * f["spot_taker"] + f["future_taker"] + f["delivery_fee"] + 3 * f["slippage"]

    def opportunities(self, snap: Snapshot) -> list[dict]:
        out = []
        for fut in snap.futures:
            if fut.base not in snap.spot:
                continue
            days = (fut.expiry - snap.ts) / DAY_MS
            if days <= 0:
                continue
            s = snap.spot[fut.base]
            gross = fut.price / s - 1
            apr = gross * 365 / days
            net_apr = (gross - self.round_trip_cost()) * 365 / days
            out.append({"symbol": fut.symbol, "base": fut.base, "days": days, "spot": s,
                        "future": fut.price, "basis": gross, "apr": apr, "net_apr": net_apr})
        return sorted(out, key=lambda o: -o["net_apr"])

    def step(self, snap: Snapshot, sl: Sleeve, broker: PaperBroker, funding_hist: dict, start_equity: float):
        notes = []
        # 1. Livraison des contrats échus : réglés au prix spot.
        for sym, p in list(sl.futures.items()):
            if snap.ts >= p["expiry"]:
                b = p["base"]
                broker.trade(sl, "delivery", sym, -p["qty"], snap.spot[b], snap.ts, base=b, reason="livraison")
                held = sl.spot.get(b, 0.0)
                if held:
                    broker.trade(sl, "spot", b, -held, snap.spot[b], snap.ts, reason="livraison")
                notes.append(f"{sym}: échéance, écart encaissé")
        # 2. Nouvelles entrées.
        lev = self.c["leverage"]
        bases = self.c["symbols"]
        held_bases = {p["base"] for p in sl.futures.values()}
        for o in self.opportunities(snap):
            b = o["base"]
            if b not in bases or b in held_bases:
                continue
            if o["days"] < self.c["min_days_to_expiry"] or o["net_apr"] < self.c["min_apr"]:
                continue
            fut = next(f for f in snap.futures if f.symbol == o["symbol"])
            budget = min(sl.equity(snap) / len(bases) * lev / (1 + lev), sl.cash * 0.98)
            qty = budget / o["spot"]
            broker.trade(sl, "spot", b, qty, o["spot"], snap.ts, reason=f"entrée basis {o['net_apr']:.1%} net")
            broker.trade(sl, "future", o["symbol"], -qty, o["future"], snap.ts, base=b, expiry=fut.expiry,
                         reason="entrée basis (hedge)")
            held_bases.add(b)
            notes.append(f"{o['symbol']}: entrée, {o['net_apr']:.1%}/an net sur {o['days']:.0f} j")
        return notes


class Rebalancer:
    """Portefeuille à poids cibles, rééquilibré quand l'écart dépasse la bande."""

    name = "rebalance"

    def __init__(self, cfg: dict):
        self.c = cfg["rebalance"]

    def weights(self, snap: Snapshot, sl: Sleeve) -> dict[str, float]:
        eq = sl.equity(snap)
        w = {a: sl.spot.get(a, 0.0) * snap.spot[a] / eq for a in self.c["targets"] if a != "USDT"}
        w["USDT"] = sl.cash / eq
        return w

    def step(self, snap: Snapshot, sl: Sleeve, broker: PaperBroker, funding_hist: dict, start_equity: float):
        tg = self.c["targets"]
        w = self.weights(snap, sl)
        first = sl.trades == 0
        if not first and max(abs(w[a] - tg[a]) for a in tg) <= self.c["band"]:
            return []
        eq = sl.equity(snap)
        # ventes d'abord pour libérer du cash
        orders = sorted(((a, (tg[a] - w[a]) * eq / snap.spot[a]) for a in tg if a != "USDT"), key=lambda x: x[1])
        for a, dq in orders:
            if dq > 0:
                dq = min(dq, sl.cash / (snap.spot[a] * 1.002))
            broker.trade(sl, "spot", a, dq, snap.spot[a], snap.ts, reason="rééquilibrage")
        return ["rééquilibrage vers " + ", ".join(f"{a} {v:.0%}" for a, v in tg.items())]


def build_strategies(cfg: dict) -> list:
    out = []
    if cfg["funding_carry"]["enabled"]:
        out.append(FundingCarry(cfg))
    if cfg["basis"]["enabled"]:
        out.append(BasisTrade(cfg))
    if cfg["rebalance"]["enabled"]:
        out.append(Rebalancer(cfg))
    return out
