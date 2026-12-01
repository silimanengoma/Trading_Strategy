"""Chargement de la configuration (TOML, bibliothèque standard)."""
from __future__ import annotations

import tomllib
from copy import deepcopy
from pathlib import Path

DEFAULTS: dict = {
    "general": {"mode": "paper", "exchange": "binance", "capital_usdt": 10000.0, "state_dir": "state"},
    "fees": {"spot_taker": 0.001, "perp_taker": 0.0005, "future_taker": 0.0005,
             "delivery_fee": 0.0002, "slippage": 0.0002},
    "funding_carry": {"enabled": True, "allocation": 0.5, "symbols": ["BTC", "ETH"],
                      "perp_leverage": 1.0, "lookback_periods": 21, "entry_apr": 0.03,
                      "exit_apr": -0.03, "margin_rebalance": 0.5},
    "basis": {"enabled": True, "allocation": 0.25, "symbols": ["BTC", "ETH"], "leverage": 1.0,
              "min_apr": 0.08, "min_days_to_expiry": 14},
    "rebalance": {"enabled": True, "allocation": 0.25, "band": 0.05,
                  "targets": {"BTC": 0.5, "USDT": 0.5}},
    "live": {"enabled": False, "max_order_usdt": 200.0},
}


def _merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path | None = None) -> dict:
    cfg = DEFAULTS
    if path is not None and Path(path).exists():
        with open(path, "rb") as f:
            cfg = _merge(DEFAULTS, tomllib.load(f))
    total = sum(cfg[s]["allocation"] for s in ("funding_carry", "basis", "rebalance") if cfg[s]["enabled"])
    if total > 1.0 + 1e-9:
        raise ValueError(f"La somme des allocations dépasse 100 % ({total:.0%}).")
    tgt = cfg["rebalance"]["targets"]
    if abs(sum(tgt.values()) - 1.0) > 1e-6:
        raise ValueError("Les poids cibles du rééquilibrage doivent faire 100 %.")
    return cfg
