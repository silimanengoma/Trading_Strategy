# Backtest du socle de rendement

Données : historique public des taux de financement Binance USDⓈ-M (BTCUSDT, ETHUSDT), toutes les 8 h. Rendements exprimés **sur le capital total de la poche** (spot + marge), frais Binance VIP0 au marché et glissement inclus.

## Règle de config.toml (par défaut : moyenne 7 j, entrée > 3 %/an, sortie < -3 %, levier 1)

| Actif | Période | Rendement annuel | Total | Drawdown max | Temps en position | Trades | Recalages |
|---|---|---|---|---|---|---|---|
| BTC | 2019-09-10 → 2026-10-03 | 5.4% | 44.6% | -0.92% | 91% | 37 | 2 |
| ETH | 2019-11-27 → 2026-10-03 | 6.8% | 57.4% | -0.50% | 89% | 23 | 3 |

Par année : 

| Année | BTC | ETH |
|---|---|---|
| 2019 | 0.2% | 0.3% |
| 2020 | 8.0% | 14.5% |
| 2021 | 15.9% | 20.4% |
| 2022 | 1.5% | 0.2% |
| 2023 | 4.0% | 4.0% |
| 2024 | 5.5% | 6.5% |
| 2025 | 2.6% | 2.3% |
| 2026 | 0.8% | 0.3% |

## Toujours en position (levier 1)

| Actif | Période | Rendement annuel | Total | Drawdown max | Temps en position | Trades | Recalages |
|---|---|---|---|---|---|---|---|
| BTC | 2019-09-10 → 2026-10-03 | 5.8% | 49.3% | -0.76% | 100% | 1 | 3 |
| ETH | 2019-11-27 → 2026-10-03 | 7.1% | 59.5% | -0.89% | 100% | 1 | 2 |

Par année : 

| Année | BTC | ETH |
|---|---|---|
| 2019 | 1.1% | 0.3% |
| 2020 | 9.0% | 14.7% |
| 2021 | 16.5% | 20.6% |
| 2022 | 2.1% | 0.4% |
| 2023 | 4.0% | 4.2% |
| 2024 | 5.8% | 6.5% |
| 2025 | 2.4% | 2.3% |
| 2026 | 1.1% | 0.7% |

## Règle de config.toml, levier 2 (2/3 du capital en position)

| Actif | Période | Rendement annuel | Total | Drawdown max | Temps en position | Trades | Recalages |
|---|---|---|---|---|---|---|---|
| BTC | 2019-09-10 → 2026-10-03 | 7.1% | 62.3% | -1.22% | 91% | 37 | 5 |
| ETH | 2019-11-27 → 2026-10-03 | 9.2% | 82.2% | -0.67% | 89% | 23 | 5 |

Par année : 

| Année | BTC | ETH |
|---|---|---|
| 2019 | 0.3% | 0.4% |
| 2020 | 10.8% | 19.8% |
| 2021 | 21.8% | 28.1% |
| 2022 | 2.0% | 0.3% |
| 2023 | 5.1% | 5.1% |
| 2024 | 6.9% | 8.5% |
| 2025 | 3.5% | 3.1% |
| 2026 | 1.1% | 0.4% |

## Règle nerveuse (moyenne 3 j, entrée > 8 %/an, sortie < 0)

| Actif | Période | Rendement annuel | Total | Drawdown max | Temps en position | Trades | Recalages |
|---|---|---|---|---|---|---|---|
| BTC | 2019-09-10 → 2026-10-03 | 4.8% | 39.3% | -0.78% | 74% | 69 | 2 |
| ETH | 2019-11-27 → 2026-10-03 | 6.1% | 50.1% | -1.15% | 73% | 55 | 3 |

Par année : 

| Année | BTC | ETH |
|---|---|---|
| 2019 | 0.4% | 0.3% |
| 2020 | 7.6% | 14.2% |
| 2021 | 15.7% | 19.8% |
| 2022 | -0.1% | -0.9% |
| 2023 | 3.4% | 3.4% |
| 2024 | 5.5% | 6.0% |
| 2025 | 1.5% | 0.6% |
| 2026 | 0.7% | 0.2% |

## Niveau actuel du financement

| Actif | 30 derniers jours (annualisé) | 90 derniers jours | Dernier taux |
|---|---|---|---|
| BTC | 5.3% | 6.4% | 0.4% (au 2026-10-03) |
| ETH | 4.8% | 4.8% | 0.1% (au 2026-10-03) |

## Rééquilibrage 50 % BTC / 50 % USDT (bande 5 points)

Période 2023-10-31 → 2026-10-03 (seule période où l'historique local contient le prix), 14 rééquilibrages.

| Portefeuille | Rendement annuel | Total | Drawdown max |
|---|---|---|---|
| 50/50 rééquilibré | 19.8% | 69.5% | -29.7% |
| 50/50 sans rééquilibrage | 20.8% | 73.8% | -41.9% |
| 100 % BTC | 36.3% | 147.5% | -53.3% |
