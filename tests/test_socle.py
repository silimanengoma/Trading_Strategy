import copy

import numpy as np
import pandas as pd
import pytest

from socle.backtest import CarryParams, backtest_carry, backtest_rebalance
from socle.config import DEFAULTS, load_config
from socle.engine import Engine
from socle.market import FundingEvent, Future, Snapshot
from socle.portfolio import LiveBroker, PaperBroker, Sleeve, _apply_derivative, check_live_allowed

H8 = 8 * 3600 * 1000
DAY = 86_400_000


def cfg(**over):
    c = copy.deepcopy(DEFAULTS)
    for path, v in over.items():
        sec, key = path.split("__")
        c[sec][key] = v
    return c


class FakeMarket:
    """Marché synthétique : prix et taux pilotés par le test."""

    def __init__(self, price=100.0, rate=0.0003, futures=None):
        self.ts, self.price, self.rate, self.futures = 10 * DAY, price, rate, futures or []

    def snapshot(self):
        p = {"BTC": self.price, "ETH": self.price / 20}
        return Snapshot(self.ts, p, dict(p), {b: self.rate for b in p}, list(self.futures))

    def funding_events(self, base, since):
        mark = self.price if base == "BTC" else self.price / 20
        return [FundingEvent(base, self.ts, self.rate, mark)] if self.ts > since else []

    def funding_history(self, base, n):
        return [self.rate] * n

    def tick(self, price=None):
        self.ts += H8
        if price is not None:
            self.price = price


def test_derivative_accounting():
    pos = {"qty": 0.0, "entry": 0.0}
    assert _apply_derivative(pos, -2, 100) == 0
    assert _apply_derivative(pos, 1, 90) == pytest.approx(10)  # rachat partiel d'un short gagnant
    assert pos == {"qty": -1, "entry": 100}
    assert _apply_derivative(pos, 3, 110) == pytest.approx(-10)  # retournement
    assert pos["qty"] == pytest.approx(2) and pos["entry"] == 110


def test_paper_fees_and_slippage():
    fees = DEFAULTS["fees"]
    sl, br = Sleeve("x", 1000.0), PaperBroker(fees)
    br.trade(sl, "spot", "BTC", 1, 100, 0)
    px = 100 * (1 + fees["slippage"])
    assert sl.cash == pytest.approx(1000 - px - px * fees["spot_taker"])
    assert sl.spot["BTC"] == 1


def test_carry_is_delta_neutral_and_collects_funding():
    c = cfg(basis__enabled=False, rebalance__enabled=False, funding_carry__allocation=1.0)
    eng = Engine(c, persist=False)
    mk = FakeMarket(price=100.0, rate=0.0003)
    eng.step(mk)  # amorçage + entrée
    sl = eng.state["sleeves"]["funding_carry"]
    assert sl["spot"]["BTC"] == pytest.approx(-sl["perps"]["BTC"]["qty"])
    eq0 = eng.summary()["total"]
    mk.tick(price=130.0)  # +30 % : la valeur ne doit presque pas bouger (hors financement)
    eng.step(mk)
    s = eng.summary()
    funding = s["sleeves"]["funding_carry"]["funding"]
    assert funding > 0
    assert s["total"] - funding == pytest.approx(eq0, rel=2e-3)


def test_carry_exits_on_negative_funding():
    c = cfg(basis__enabled=False, rebalance__enabled=False)
    eng = Engine(c, persist=False)
    mk = FakeMarket(rate=0.0003)
    eng.step(mk)
    assert eng.state["sleeves"]["funding_carry"]["perps"]
    mk.rate = -0.0005
    for _ in range(25):
        mk.tick()
        eng.step(mk)
    sl = eng.state["sleeves"]["funding_carry"]
    assert not sl["perps"] and not sl["spot"]


def test_basis_entry_and_delivery():
    c = cfg(funding_carry__enabled=False, rebalance__enabled=False, basis__allocation=1.0)
    eng = Engine(c, persist=False)
    expiry = 10 * DAY + 90 * DAY
    mk = FakeMarket(price=100.0, rate=0.0)
    mk.futures = [Future("BTC/USDT:USDT-X", "BTC", expiry, 103.0)]  # ~12 %/an brut
    eng.step(mk)
    sl = eng.state["sleeves"]["basis"]
    assert sl["futures"]["BTC/USDT:USDT-X"]["qty"] < 0
    mk.ts = expiry
    mk.price = 80.0  # le prix a baissé : sans importance, l'écart est verrouillé
    mk.futures = []
    eng.step(mk)
    s = eng.summary()
    assert not eng.state["sleeves"]["basis"]["futures"]
    pnl = s["pnl"]
    notional = 10000 * 0.5 / 2  # levier 1, deux actifs => 2 500 USDT par actif, seul BTC est entré
    assert 0.02 * notional < pnl < 0.03 * notional  # ~3 % brut moins les frais


def test_rebalancer_respects_band():
    c = cfg(funding_carry__enabled=False, basis__enabled=False, rebalance__allocation=1.0)
    eng = Engine(c, persist=False)
    mk = FakeMarket(price=100.0)
    eng.step(mk)
    n = eng.state["sleeves"]["rebalance"]["trades"]
    mk.tick(price=110.0)  # poids BTC ~52 % : dans la bande
    eng.step(mk)
    assert eng.state["sleeves"]["rebalance"]["trades"] == n
    mk.tick(price=150.0)  # poids BTC ~60 % : hors bande
    eng.step(mk)
    assert eng.state["sleeves"]["rebalance"]["trades"] == n + 1


def test_live_is_locked_by_default(monkeypatch):
    monkeypatch.delenv("SOCLE_LIVE_CONFIRM", raising=False)
    with pytest.raises(PermissionError):
        check_live_allowed(load_config(None))
    c = cfg(general__mode="live")
    with pytest.raises(PermissionError):
        Engine(c, persist=False)
    c["live"]["enabled"] = True
    with pytest.raises(PermissionError):
        LiveBroker(c)


def test_default_config_file_is_paper():
    c = load_config("config.toml")
    assert c["general"]["mode"] == "paper" and c["live"]["enabled"] is False


def test_backtest_no_funding_only_costs():
    df = pd.DataFrame({"ts": np.arange(200) * H8, "rate": 0.0, "mark": np.nan})
    bt = backtest_carry(df, CarryParams(always_on=True))
    assert bt["equity"].iloc[-1] < 1.0
    bt2 = backtest_carry(df, CarryParams())  # 0 % < seuil d'entrée : jamais en position
    assert bt2["equity"].iloc[-1] == 1.0


def test_backtest_constant_funding_yield():
    rate = 0.0001  # 10,95 %/an sur le notionnel
    df = pd.DataFrame({"ts": np.arange(1095) * H8, "rate": rate, "mark": np.nan})
    bt = backtest_carry(df, CarryParams(always_on=True))
    assert bt["equity"].iloc[-1] - 1 == pytest.approx(0.5 * 0.1095, abs=0.006)  # levier 1 => moitié


def test_rebalance_backtest_runs():
    df = pd.DataFrame({"ts": np.arange(4), "mark": [100.0, 150.0, 100.0, 150.0]})
    rb = backtest_rebalance(df)
    assert rb.attrs["rebalances"] == 3
