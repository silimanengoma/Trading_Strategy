"""Backtest historique du funding carry sur les taux publics Binance (data/*.csv).

Modèle (par actif, capital de la poche = 1) :
- part en position = L / (1 + L) (le reste est la marge du short) ;
- à chaque période de 8 h en position, gain = part * taux de financement ;
- entrée/sortie selon la moyenne glissante des N derniers taux, décidée APRÈS
  observation (aucun regard vers le futur) ;
- frais d'entrée et de sortie sur les deux jambes + glissement ;
- recalage de marge (fermer/rouvrir) quand le short perd margin_rebalance * marge,
  simulé seulement là où l'historique contient le prix (depuis fin 2023) ;
- capital non investi rémunéré à idle_apr (0 par défaut).
Non modélisé : écart spot/perp à l'entrée et à la sortie (bruit de quelques points de base),
risque de contrepartie de la plateforme.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .market import FUNDING_PERIODS_PER_YEAR, load_funding_csv


@dataclass
class CarryParams:
    lookback: int = 21
    entry_apr: float = 0.03
    exit_apr: float = -0.03
    leverage: float = 1.0
    margin_rebalance: float = 0.5
    spot_fee: float = 0.001
    perp_fee: float = 0.0005
    slippage: float = 0.0002
    idle_apr: float = 0.0
    always_on: bool = False


def backtest_carry(df: pd.DataFrame, p: CarryParams) -> pd.DataFrame:
    rates = df["rate"].to_numpy(float)
    marks = df["mark"].to_numpy(float)
    n = len(rates)
    frac = p.leverage / (1 + p.leverage)
    leg_cost = frac * (p.spot_fee + p.perp_fee + 2 * p.slippage)  # coût d'une entrée OU d'une sortie
    idle = p.idle_apr / FUNDING_PERIODS_PER_YEAR
    roll = pd.Series(rates).rolling(p.lookback).mean().to_numpy() * FUNDING_PERIODS_PER_YEAR

    eq = np.empty(n)
    pos = np.zeros(n, dtype=bool)
    e, in_pos, entry_px = 1.0, False, np.nan
    trades = rebal = 0
    funding_sum = fees_sum = 0.0
    for i in range(n):
        if in_pos:
            g = frac * rates[i]
            funding_sum += g * e
            e *= 1 + g
            e *= 1 + idle * (1 - frac)
            m = marks[i]
            if not np.isnan(m):
                if np.isnan(entry_px):
                    entry_px = m
                elif (m / entry_px - 1) * p.leverage > p.margin_rebalance:
                    fees_sum += 2 * leg_cost * e
                    e *= 1 - 2 * leg_cost
                    entry_px, rebal = m, rebal + 1
        else:
            e *= 1 + idle
        # décision pour la période suivante
        if p.always_on:
            want = True
        elif np.isnan(roll[i]):
            want = in_pos
        elif not in_pos:
            want = roll[i] > p.entry_apr
        else:
            want = roll[i] >= p.exit_apr
        if want != in_pos:
            fees_sum += leg_cost * e
            e *= 1 - leg_cost
            trades += 1
            in_pos = want
            entry_px = marks[i]
        eq[i] = e
        pos[i] = in_pos
    out = pd.DataFrame({"ts": df["ts"].to_numpy(), "equity": eq, "in_pos": pos, "rate": rates})
    out.attrs.update(trades=trades, rebalances=rebal, funding=funding_sum, fees=fees_sum)
    return out


def stats(bt: pd.DataFrame) -> dict:
    t = pd.to_datetime(bt["ts"], unit="ms")
    years = (t.iloc[-1] - t.iloc[0]).total_seconds() / (365.25 * 86400)
    eq = bt["equity"]
    dd = (eq / eq.cummax() - 1).min()
    return {"début": t.iloc[0].date(), "fin": t.iloc[-1].date(), "années": round(years, 2),
            "rendement_total": eq.iloc[-1] - 1, "rendement_annuel": eq.iloc[-1] ** (1 / years) - 1,
            "drawdown_max": dd, "temps_en_position": bt["in_pos"].mean(),
            "trades": bt.attrs["trades"], "recalages": bt.attrs["rebalances"],
            "financement": bt.attrs["funding"], "frais": bt.attrs["fees"]}


def yearly(bt: pd.DataFrame) -> pd.Series:
    t = pd.to_datetime(bt["ts"], unit="ms")
    s = pd.Series(bt["equity"].to_numpy(), index=t)
    ends = s.groupby(s.index.year).last()
    starts = ends.shift(1).fillna(1.0)
    return ends / starts - 1


def backtest_rebalance(prices: pd.DataFrame, target: float = 0.5, band: float = 0.05,
                       fee: float = 0.001, slippage: float = 0.0002) -> pd.DataFrame:
    """50/50 BTC/USDT rééquilibré à bande fixe, comparé au buy & hold."""
    px = prices["mark"].to_numpy(float)
    cash, qty = 1 - target, target / px[0]
    cash -= target * (fee + slippage)
    vals, n_reb = [], 0
    for p_ in px:
        v = cash + qty * p_
        w = qty * p_ / v
        if abs(w - target) > band:
            dq = (target * v - qty * p_) / p_
            cost = abs(dq) * p_ * (fee + slippage)
            cash -= dq * p_ + cost
            qty += dq
            n_reb += 1
        vals.append(cash + qty * p_)
    out = pd.DataFrame({"ts": prices["ts"].to_numpy(), "rebalanced": vals,
                        "hold_50_50": (1 - target) + target * px / px[0],
                        "btc_only": px / px[0]})
    out.attrs["rebalances"] = n_reb
    return out


def run_full_report(bases=("BTC", "ETH"), cfg: dict | None = None) -> str:
    """Produit le rapport Markdown complet."""
    fees = (cfg or {}).get("fees", {})
    fc = (cfg or {}).get("funding_carry", {})
    base_p = dict(lookback=fc.get("lookback_periods", 21), entry_apr=fc.get("entry_apr", 0.03),
                  exit_apr=fc.get("exit_apr", -0.03), leverage=fc.get("perp_leverage", 1.0),
                  margin_rebalance=fc.get("margin_rebalance", 0.5),
                  spot_fee=fees.get("spot_taker", 0.001), perp_fee=fees.get("perp_taker", 0.0005),
                  slippage=fees.get("slippage", 0.0002))
    lines = ["# Backtest du socle de rendement", "",
             "Données : historique public des taux de financement Binance USDⓈ-M (BTCUSDT, ETHUSDT), "
             "toutes les 8 h. Rendements exprimés **sur le capital total de la poche** "
             "(spot + marge), frais Binance VIP0 au marché et glissement inclus.", ""]
    scenarios = [
        ("Règle de config.toml (par défaut : moyenne 7 j, entrée > 3 %/an, sortie < -3 %, levier 1)", {}),
        ("Toujours en position (levier 1)", {"always_on": True}),
        ("Règle de config.toml, levier 2 (2/3 du capital en position)", {"leverage": 2.0}),
        ("Règle nerveuse (moyenne 3 j, entrée > 8 %/an, sortie < 0)", {"lookback": 9, "entry_apr": 0.08, "exit_apr": 0.0}),
    ]
    dfs = {b: load_funding_csv(b) for b in bases}
    for title, over in scenarios:
        p = CarryParams(**{**base_p, **over})
        lines += [f"## {title}", "",
                  "| Actif | Période | Rendement annuel | Total | Drawdown max | Temps en position | Trades | Recalages |",
                  "|---|---|---|---|---|---|---|---|"]
        yrs = {}
        for b, df in dfs.items():
            bt = backtest_carry(df, p)
            s = stats(bt)
            yrs[b] = yearly(bt)
            lines.append(f"| {b} | {s['début']} → {s['fin']} | {s['rendement_annuel']:.1%} | "
                         f"{s['rendement_total']:.1%} | {s['drawdown_max']:.2%} | "
                         f"{s['temps_en_position']:.0%} | {s['trades']} | {s['recalages']} |")
        lines += ["", "Par année : ", "", "| Année | " + " | ".join(bases) + " |",
                  "|---|" + "---|" * len(bases)]
        for y in sorted(set().union(*(v.index for v in yrs.values()))):
            lines.append(f"| {y} | " + " | ".join(f"{yrs[b].get(y, float('nan')):.1%}" for b in bases) + " |")
        lines.append("")
    # Derniers 90 jours : rendement attendu à court terme
    lines += ["## Niveau actuel du financement", "", "| Actif | 30 derniers jours (annualisé) | 90 derniers jours | Dernier taux |",
              "|---|---|---|---|"]
    for b, df in dfs.items():
        r = df["rate"]
        lines.append(f"| {b} | {r.tail(90).mean() * FUNDING_PERIODS_PER_YEAR:.1%} | "
                     f"{r.tail(270).mean() * FUNDING_PERIODS_PER_YEAR:.1%} | "
                     f"{r.iloc[-1] * FUNDING_PERIODS_PER_YEAR:.1%} (au {pd.to_datetime(df['ts'].iloc[-1], unit='ms').date()}) |")
    lines.append("")
    # Rééquilibrage
    btc = dfs.get("BTC")
    if btc is not None:
        pr = btc.dropna(subset=["mark"])
        pr = pr[pr["mark"] > 0]
        rb = backtest_rebalance(pr, fee=fees.get("spot_taker", 0.001), slippage=fees.get("slippage", 0.0002))
        t = pd.to_datetime(rb["ts"], unit="ms")
        yrs_ = (t.iloc[-1] - t.iloc[0]).total_seconds() / (365.25 * 86400)

        def row(col, name):
            v = rb[col]
            return (f"| {name} | {v.iloc[-1] ** (1 / yrs_) - 1:.1%} | {v.iloc[-1] - 1:.1%} | "
                    f"{(v / v.cummax() - 1).min():.1%} |")

        lines += ["## Rééquilibrage 50 % BTC / 50 % USDT (bande 5 points)", "",
                  f"Période {t.iloc[0].date()} → {t.iloc[-1].date()} (seule période où l'historique local contient le prix), "
                  f"{rb.attrs['rebalances']} rééquilibrages.", "",
                  "| Portefeuille | Rendement annuel | Total | Drawdown max |", "|---|---|---|---|",
                  row("rebalanced", "50/50 rééquilibré"), row("hold_50_50", "50/50 sans rééquilibrage"),
                  row("btc_only", "100 % BTC"), ""]
    return "\n".join(lines)
