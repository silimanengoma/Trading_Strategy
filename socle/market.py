"""Sources de données de marché.

- CcxtMarket : données publiques en direct de Binance (aucune clé API nécessaire).
- ReplayMarket : rejoue l'historique local (data/*.csv) pour la démo et les tests.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
FUNDING_PERIODS_PER_YEAR = 3 * 365  # financement toutes les 8 h sur BTC/ETH


@dataclass
class FundingEvent:
    base: str
    ts: int          # ms
    rate: float
    mark: float


@dataclass
class Future:
    symbol: str
    base: str
    expiry: int      # ms
    price: float


@dataclass
class Snapshot:
    ts: int                                   # ms
    spot: dict[str, float]                    # base -> prix spot
    perp_mark: dict[str, float]               # base -> prix mark du perpétuel
    predicted_funding: dict[str, float]       # base -> prochain taux estimé
    futures: list[Future] = field(default_factory=list)


def load_funding_csv(base: str, data_dir: Path = DATA_DIR) -> pd.DataFrame:
    """Historique Binance USDⓈ-M : fundingTime (ms), fundingRate, markPrice."""
    df = pd.read_csv(data_dir / f"{base}_funding.csv")
    df["ts"] = df["fundingTime"].astype("int64")
    df = df.sort_values("ts").drop_duplicates("ts").reset_index(drop=True)
    return df[["ts", "fundingRate", "markPrice"]].rename(columns={"fundingRate": "rate", "markPrice": "mark"})


class CcxtMarket:
    """Données publiques Binance via ccxt. N'utilise jamais de clé API."""

    def __init__(self, bases: list[str]):
        import ccxt  # import local : la démo hors-ligne n'en a pas besoin

        self.bases = bases
        self.spot_ex = ccxt.binance({"enableRateLimit": True})
        self.perp_ex = ccxt.binanceusdm({"enableRateLimit": True})
        self.perp_ex.load_markets()

    def _perp(self, base: str) -> str:
        return f"{base}/USDT:USDT"

    def snapshot(self) -> Snapshot:
        now = int(time.time() * 1000)
        spot = {b: float(self.spot_ex.fetch_ticker(f"{b}/USDT")["last"]) for b in self.bases}
        mark, pred = {}, {}
        for b in self.bases:
            fr = self.perp_ex.fetch_funding_rate(self._perp(b))
            mark[b] = float(fr["markPrice"])
            pred[b] = float(fr["fundingRate"])
        futures = []
        dated = [m for m in self.perp_ex.markets.values()
                 if m.get("type") == "future" and m.get("base") in self.bases
                 and m.get("quote") == "USDT" and m.get("active") and m.get("expiry")]
        if dated:
            tickers = self.perp_ex.fetch_tickers([m["symbol"] for m in dated])
            for m in dated:
                t = tickers.get(m["symbol"])
                if t and t.get("last"):
                    futures.append(Future(m["symbol"], m["base"], int(m["expiry"]), float(t["last"])))
        return Snapshot(now, spot, mark, pred, futures)

    def funding_events(self, base: str, since_ms: int) -> list[FundingEvent]:
        rows = self.perp_ex.fetch_funding_rate_history(self._perp(base), since=since_ms + 1, limit=1000)
        out = []
        for r in rows:
            info = r.get("info", {})
            m = info.get("markPrice")
            out.append(FundingEvent(base, int(r["timestamp"]), float(r["fundingRate"]),
                                    float(m) if m not in (None, "") else float("nan")))
        return [e for e in out if e.ts > since_ms]

    def funding_history(self, base: str, n: int) -> list[float]:
        since = int(time.time() * 1000) - (n + 2) * 8 * 3600 * 1000
        return [e.rate for e in self.funding_events(base, since)][-n:]

    def download_history(self, base: str, start_ms: int, data_dir: Path = DATA_DIR) -> Path:
        """Télécharge tout l'historique de financement et met à jour data/<BASE>_funding.csv."""
        rows, since = [], start_ms
        while True:
            batch = self.perp_ex.fetch_funding_rate_history(self._perp(base), since=since, limit=1000)
            if not batch:
                break
            rows += batch
            since = int(batch[-1]["timestamp"]) + 1
            if len(batch) < 1000:
                break
        df = pd.DataFrame({
            "fundingTime": [int(r["timestamp"]) for r in rows],
            "fundingRate": [float(r["fundingRate"]) for r in rows],
            "markPrice": [r.get("info", {}).get("markPrice") for r in rows],
        })
        path = data_dir / f"{base}_funding.csv"
        df.to_csv(path, index=False)
        return path


class ReplayMarket:
    """Rejoue l'historique local, période de 8 h par période de 8 h.

    Approximations : le prix spot est pris égal au prix mark du perpétuel, et il n'y a pas
    d'historique de futures trimestriels (le basis trade reste donc inactif en rejeu).
    """

    def __init__(self, bases: list[str], start: str | None = None, end: str | None = None,
                 data_dir: Path = DATA_DIR):
        self.bases = bases
        frames = {}
        for b in bases:
            df = load_funding_csv(b, data_dir).dropna(subset=["mark"])
            df["slot"] = (df["ts"] // 1000 // 3600).astype("int64")  # aligne les ±1 ms
            frames[b] = df.set_index("slot")
        slots = sorted(set.intersection(*(set(f.index) for f in frames.values())))
        if start:
            slots = [s for s in slots if s * 3600 * 1000 >= pd.Timestamp(start, tz="UTC").value // 10**6]
        if end:
            slots = [s for s in slots if s * 3600 * 1000 <= pd.Timestamp(end, tz="UTC").value // 10**6]
        self.frames, self.slots, self.i = frames, slots, 0

    def __len__(self) -> int:
        return len(self.slots)

    def advance(self) -> bool:
        self.i += 1
        return self.i < len(self.slots)

    def _row(self, b: str):
        return self.frames[b].loc[self.slots[self.i]]

    def snapshot(self) -> Snapshot:
        ts = int(self.slots[self.i]) * 3600 * 1000
        spot = {b: float(self._row(b)["mark"]) for b in self.bases}
        nxt = min(self.i + 1, len(self.slots) - 1)
        pred = {b: float(self.frames[b].loc[self.slots[nxt]]["rate"]) for b in self.bases}
        return Snapshot(ts, spot, dict(spot), pred, [])

    def funding_events(self, base: str, since_ms: int) -> list[FundingEvent]:
        r = self._row(base)
        ts = int(self.slots[self.i]) * 3600 * 1000
        return [FundingEvent(base, ts, float(r["rate"]), float(r["mark"]))] if ts > since_ms else []

    def funding_history(self, base: str, n: int) -> list[float]:
        f = self.frames[base]
        pos = f.index.get_loc(self.slots[self.i])
        return f["rate"].iloc[max(0, pos - n):pos].tolist()
