"""Comptabilité des poches (sleeves) et exécution papier / réelle."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field

from .market import Snapshot


@dataclass
class Sleeve:
    """Sous-compte d'une stratégie. Montants en USDT."""
    name: str
    cash: float
    spot: dict[str, float] = field(default_factory=dict)       # base -> quantité
    perps: dict[str, dict] = field(default_factory=dict)       # base -> {qty, entry}
    futures: dict[str, dict] = field(default_factory=dict)     # symbole -> {base, qty, entry, expiry}
    fees_paid: float = 0.0
    funding_received: float = 0.0
    realized_pnl: float = 0.0
    trades: int = 0

    def equity(self, snap: Snapshot) -> float:
        eq = self.cash
        eq += sum(q * snap.spot[b] for b, q in self.spot.items() if q)
        eq += sum(p["qty"] * (snap.perp_mark[b] - p["entry"]) for b, p in self.perps.items() if p["qty"])
        fut_px = {f.symbol: f.price for f in snap.futures}
        for s, p in self.futures.items():
            px = fut_px.get(s, snap.spot[p["base"]])
            eq += p["qty"] * (px - p["entry"])
        return eq

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Sleeve":
        return cls(**d)


def _apply_derivative(pos: dict, dq: float, px: float) -> float:
    """Met à jour une position dérivée (qty signée, prix moyen). Renvoie le PnL réalisé."""
    q, e = pos.get("qty", 0.0), pos.get("entry", 0.0)
    realized = 0.0
    if q == 0 or q * dq > 0:
        nq = q + dq
        pos["entry"] = (q * e + dq * px) / nq
        pos["qty"] = nq
        return 0.0
    close = min(abs(dq), abs(q)) * (1 if dq > 0 else -1)
    realized = -close * (px - e)
    q += close
    rest = dq - close
    if abs(q) < 1e-12:
        q, e = 0.0, 0.0
    if abs(rest) > 1e-12:
        q, e = rest, px
    pos["qty"], pos["entry"] = q, e
    return realized


class PaperBroker:
    """Exécution simulée : prix de marché ± glissement, frais Binance inclus."""

    live = False

    def __init__(self, fees: dict, log: list | None = None):
        self.fees = fees
        self.log = log if log is not None else []

    def _fee_rate(self, kind: str) -> float:
        return {"spot": self.fees["spot_taker"], "perp": self.fees["perp_taker"],
                "future": self.fees["future_taker"], "delivery": self.fees["delivery_fee"]}[kind]

    def trade(self, sl: Sleeve, kind: str, key: str, qty: float, price: float, ts: int,
              base: str | None = None, expiry: int | None = None, reason: str = "") -> None:
        """kind: spot | perp | future | delivery. qty signée (+ achat, - vente)."""
        if abs(qty) < 1e-12:
            return
        slip = 0.0 if kind == "delivery" else self.fees["slippage"]
        px = price * (1 + slip) if qty > 0 else price * (1 - slip)
        self._execute_real(kind, key, qty, price)
        fee = abs(qty) * px * self._fee_rate(kind)
        sl.fees_paid += fee
        sl.cash -= fee
        if kind == "spot":
            sl.cash -= qty * px
            sl.spot[key] = sl.spot.get(key, 0.0) + qty
            if abs(sl.spot[key]) < 1e-12:
                sl.spot.pop(key)
        elif kind == "perp":
            pos = sl.perps.setdefault(key, {"qty": 0.0, "entry": 0.0})
            r = _apply_derivative(pos, qty, px)
            sl.cash += r
            sl.realized_pnl += r
            if pos["qty"] == 0:
                sl.perps.pop(key)
        else:  # future / delivery
            pos = sl.futures.setdefault(key, {"base": base, "qty": 0.0, "entry": 0.0, "expiry": expiry})
            r = _apply_derivative(pos, qty, px)
            sl.cash += r
            sl.realized_pnl += r
            if pos["qty"] == 0:
                sl.futures.pop(key)
        sl.trades += 1
        self.log.append({"ts": ts, "sleeve": sl.name, "kind": kind, "instrument": key,
                         "qty": qty, "price": px, "fee": fee, "reason": reason})

    def _execute_real(self, kind: str, key: str, qty: float, price: float) -> None:
        """Rien en papier. Surchargé par LiveBroker."""


LIVE_CONFIRM_VALUE = "JE_COMPRENDS_LES_RISQUES"


class LiveBroker(PaperBroker):
    """Envoie de vrais ordres au marché sur Binance, en plus de la comptabilité locale.

    Ne peut être construit que si les trois verrous sont ouverts (voir config.toml, [live]).
    Non testé contre un compte réel : à valider d'abord avec de très petits montants.
    """

    live = True

    def __init__(self, cfg: dict, log: list | None = None):
        check_live_allowed(cfg)
        super().__init__(cfg["fees"], log)
        import ccxt

        creds = {"apiKey": os.environ["BINANCE_API_KEY"], "secret": os.environ["BINANCE_API_SECRET"],
                 "enableRateLimit": True}
        self.spot_ex = ccxt.binance(creds)
        self.perp_ex = ccxt.binanceusdm(creds)
        self.max_order = float(cfg["live"]["max_order_usdt"])

    def _execute_real(self, kind: str, key: str, qty: float, price: float) -> None:
        if kind == "delivery":
            return  # réglée automatiquement par Binance à l'échéance
        if abs(qty) * price > self.max_order:
            raise RuntimeError(f"Ordre de {abs(qty) * price:.0f} USDT au-dessus du plafond "
                               f"live.max_order_usdt={self.max_order:.0f}. Ordre refusé.")
        side = "buy" if qty > 0 else "sell"
        ex, sym = {"spot": (self.spot_ex, f"{key}/USDT"),
                   "perp": (self.perp_ex, f"{key}/USDT:USDT")}.get(kind, (self.perp_ex, key))
        ex.load_markets()
        amount = float(ex.amount_to_precision(sym, abs(qty)))
        ex.create_order(sym, "market", side, amount)


def check_live_allowed(cfg: dict) -> None:
    problems = []
    if cfg["general"]["mode"] != "live":
        problems.append('general.mode doit valoir "live"')
    if not cfg["live"]["enabled"]:
        problems.append("live.enabled doit valoir true")
    if os.environ.get("SOCLE_LIVE_CONFIRM") != LIVE_CONFIRM_VALUE:
        problems.append(f"la variable SOCLE_LIVE_CONFIRM doit valoir {LIVE_CONFIRM_VALUE}")
    if not (os.environ.get("BINANCE_API_KEY") and os.environ.get("BINANCE_API_SECRET")):
        problems.append("BINANCE_API_KEY et BINANCE_API_SECRET doivent être définies")
    if problems:
        raise PermissionError("Mode réel refusé : " + "; ".join(problems) + ".")
