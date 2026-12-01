"""Point d'entrée : python -m socle <commande>.

Commandes :
  backtest   rapport historique (hors-ligne, données locales)
  demo       rejoue l'historique dans le moteur papier complet (hors-ligne)
  scan       taux de financement et basis actuels sur Binance (données publiques)
  run        moteur papier en direct (une fois avec --once, sinon en boucle)
  status     état du portefeuille papier
  download   met à jour data/*.csv depuis Binance
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .config import load_config
from .engine import Engine, all_bases, fmt_ts
from .market import FUNDING_PERIODS_PER_YEAR

ROOT = Path(__file__).resolve().parent.parent


def _print_summary(eng: Engine) -> None:
    s = eng.summary()
    cap = eng.state["start_capital"]
    print(f"\nCapital de départ : {cap:,.2f} USDT  |  valeur actuelle : {s['total']:,.2f} USDT  "
          f"|  PnL : {s['pnl']:+,.2f} USDT ({s['pnl'] / cap:+.2%})")
    for k, v in s["sleeves"].items():
        print(f"  - {k:<14} {v['equity']:>12,.2f} USDT | financement reçu {v['funding']:>9,.2f} | "
              f"frais {v['fees']:>8,.2f} | trades {v['trades']}")
        for b, q in v["spot"].items():
            print(f"      spot {b}: {q:.6f}")
        for b, p in v["perps"].items():
            print(f"      perp {b}: {p['qty']:.6f} @ {p['entry']:,.2f}")
        for sym, p in v["futures"].items():
            print(f"      future {sym}: {p['qty']:.6f} @ {p['entry']:,.2f} (échéance {fmt_ts(p['expiry'])})")


def cmd_backtest(cfg, args):
    from .backtest import run_full_report

    rep = run_full_report(cfg=cfg)
    out = ROOT / "reports" / "backtest.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text(rep)
    print(rep)
    print(f"\nRapport écrit dans {out}")


def cmd_demo(cfg, args):
    from .market import ReplayMarket

    cfg = json.loads(json.dumps(cfg))
    cfg["general"]["mode"] = "paper"  # la démo n'envoie jamais d'ordre
    mk = ReplayMarket(all_bases(cfg), start=args.start, end=args.end)
    eng = Engine(cfg, state_dir=ROOT / "state_demo", persist=False)
    notes_count = 0
    while True:
        for n in eng.step(mk):
            notes_count += 1
            if args.verbose:
                print(fmt_ts(eng.last_snapshot.ts), n)
        if not mk.advance():
            break
    print(f"Rejeu de {fmt_ts(eng.state['started_at'])} "
          f"à {fmt_ts(eng.last_snapshot.ts)} ({len(mk)} périodes de 8 h, {notes_count} décisions).")
    print("Note : pas d'historique de futures trimestriels en local, le basis trade reste inactif en démo.")
    _print_summary(eng)


def cmd_scan(cfg, args):
    from .market import CcxtMarket
    from .strategies import BasisTrade

    mk = CcxtMarket(all_bases(cfg))
    snap = mk.snapshot()
    print(f"Marché au {fmt_ts(snap.ts)}\n")
    print("Financement des perpétuels (short perp = on reçoit si positif) :")
    for b in sorted(snap.perp_mark):
        hist = mk.funding_history(b, 90)
        avg = sum(hist[-9:]) / max(1, len(hist[-9:])) * FUNDING_PERIODS_PER_YEAR
        avg30 = sum(hist) / max(1, len(hist)) * FUNDING_PERIODS_PER_YEAR
        print(f"  {b}: prochain {snap.predicted_funding[b] * FUNDING_PERIODS_PER_YEAR:6.1%}/an | "
              f"3 j {avg:6.1%}/an | 30 j {avg30:6.1%}/an | seuil d'entrée {cfg['funding_carry']['entry_apr']:.0%}")
    print("\nBasis des futures trimestriels :")
    opps = BasisTrade(cfg).opportunities(snap)
    if not opps:
        print("  aucun future daté trouvé")
    for o in opps:
        print(f"  {o['symbol']:<22} {o['days']:5.0f} j | écart {o['basis']:6.2%} | "
              f"{o['apr']:6.1%}/an brut | {o['net_apr']:6.1%}/an net de frais")


def _engine(cfg) -> Engine:
    return Engine(cfg, state_dir=ROOT / cfg["general"]["state_dir"])


def cmd_run(cfg, args):
    from .market import CcxtMarket

    eng = _engine(cfg)
    mode = "RÉEL" if eng.broker.live else "PAPIER"
    print(f"Mode {mode}. État dans {eng.dir}.")
    mk = CcxtMarket(all_bases(cfg))
    while True:
        try:
            notes = eng.step(mk)
            eng.save()
            print(f"[{fmt_ts(eng.last_snapshot.ts)}] valeur {eng.summary()['total']:,.2f} USDT")
            for n in notes:
                print("   ", n)
        except Exception as e:  # réseau, API... on réessaie au tour suivant
            print(f"Erreur : {e}", file=sys.stderr)
            if args.once:
                raise
        if args.once:
            _print_summary(eng)
            return
        time.sleep(args.interval)


def cmd_status(cfg, args):
    eng = _engine(cfg)
    if eng.state["last_run"] is None:
        print("Aucun état : lancez d'abord `python -m socle run --once`.")
        return
    try:
        from .market import CcxtMarket

        eng.last_snapshot = CcxtMarket(all_bases(cfg)).snapshot()
        _print_summary(eng)
    except Exception as e:
        print(f"Prix en direct indisponibles ({e}). Dernier état enregistré :")
        print(json.dumps(eng.state["sleeves"], indent=2))


def cmd_download(cfg, args):
    import pandas as pd

    from .market import CcxtMarket

    mk = CcxtMarket(all_bases(cfg))
    for b in all_bases(cfg):
        p = mk.download_history(b, int(pd.Timestamp("2019-09-01", tz="UTC").value // 10**6))
        print(f"{b}: {p}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="socle", description="Socle de rendement crypto (papier par défaut)")
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backtest")
    d = sub.add_parser("demo")
    d.add_argument("--start")
    d.add_argument("--end")
    d.add_argument("-v", "--verbose", action="store_true")
    sub.add_parser("scan")
    r = sub.add_parser("run")
    r.add_argument("--once", action="store_true")
    r.add_argument("--interval", type=int, default=900, help="secondes entre deux passages")
    sub.add_parser("status")
    sub.add_parser("download")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    {"backtest": cmd_backtest, "demo": cmd_demo, "scan": cmd_scan, "run": cmd_run,
     "status": cmd_status, "download": cmd_download}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
