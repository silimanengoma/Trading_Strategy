# Socle de rendement crypto

Trois stratégies « à faible risque directionnel », automatisées, **en mode papier par défaut** :

| Poche | Stratégie | Ce qu'on encaisse | Allocation par défaut |
|---|---|---|---|
| `funding_carry` | Long spot + short perpétuel (BTC, ETH) | Le taux de financement, toutes les 8 h | 50 % |
| `basis` | Long spot + short future trimestriel | L'écart future/spot, verrouillé jusqu'à l'échéance | 25 % |
| `rebalance` | 50 % BTC / 50 % USDT, rééquilibré à ±5 points | La volatilité (achat bas, vente haut) | 25 % |

Aucune clé API n'est nécessaire : le mode papier n'utilise que les données publiques de Binance.
Aucun ordre réel n'est jamais envoyé tant que vous n'ouvrez pas vous-même les trois verrous décrits plus bas.

## Installation

```bash
python3 -m venv .venv && source .venv/bin/activate   # Python 3.11 ou plus
pip install -r requirements.txt
```

## Utilisation

```bash
python -m socle backtest        # rapport historique -> reports/backtest.md (hors-ligne)
python -m socle demo -v         # rejoue 2023-2026 dans le moteur complet (hors-ligne)
python -m socle scan            # financement et basis actuels sur Binance (Internet requis)
python -m socle run --once      # un passage du moteur papier en direct
python -m socle run             # en boucle, un passage toutes les 15 min (--interval en secondes)
python -m socle status          # état et PnL du portefeuille papier
python -m socle download        # met à jour data/*.csv depuis Binance
python -m pytest -q             # tests
```

L'état papier est conservé dans `state/` : `portfolio.json` (positions), `trades.csv` (journal des ordres
simulés avec frais), `equity.csv` (courbe de valeur, par poche). Pour repartir de zéro, supprimez `state/`.

Pour le faire tourner en continu sans laisser un terminal ouvert, un `cron` toutes les 15 minutes suffit :
`*/15 * * * * cd /chemin/socle-rendement && .venv/bin/python -m socle run --once >> state/cron.log 2>&1`

## Réglages

Tout est dans `config.toml` (capital simulé, frais, seuils, allocations). Points clés :

- `funding_carry.perp_leverage = 1` : la moitié de la poche achète le spot, l'autre moitié sert de marge au
  short. Le rendement sur le capital est donc **la moitié** du taux de financement annualisé. Avec un levier 2,
  on passe à 2/3, mais le short est liquidable plus tôt (le moteur recale la position quand la perte du short
  atteint `margin_rebalance` × marge).
- `entry_apr` / `exit_apr` : on entre quand la moyenne des 7 derniers jours dépasse 3 %/an, on sort sous -3 %.
  Le backtest montre qu'entrer et sortir souvent coûte plus en frais que ça ne rapporte.
- `basis.min_apr = 8 %` : écart annualisé minimum, **net de frais**, pour ouvrir un basis trade.

## Passer en réel (à vos risques)

Le programme refuse d'envoyer un ordre réel sauf si les trois conditions sont réunies :

1. `general.mode = "live"` dans `config.toml` ;
2. `live.enabled = true` dans `config.toml` ;
3. la variable d'environnement `SOCLE_LIVE_CONFIRM=JE_COMPRENDS_LES_RISQUES`,

plus `BINANCE_API_KEY` et `BINANCE_API_SECRET` dans l'environnement (jamais dans un fichier). Chaque ordre est
plafonné par `live.max_order_usdt` (200 USDT par défaut). Utilisez une clé **sans droit de retrait**.
Le code d'exécution réelle n'a pas pu être testé contre un vrai compte : commencez avec de très petits montants
et vérifiez chaque ordre sur Binance. Le moteur suppose un compte où le spot et les futures USDⓈ-M partagent
le collatéral (ou que vous avez transféré la marge du short vers le portefeuille futures).

## Limites connues

- Données historiques : les taux de financement Binance BTCUSDT/ETHUSDT de sept. 2019 à oct. 2026 sont fournis
  dans `data/` (copie publique, prix inclus seulement depuis fin 2023). `python -m socle download` les
  remplace par la version officielle téléchargée chez Binance.
- Le basis trade n'a pas d'historique local : il fonctionne en papier en direct, mais n'est pas backtesté.
- Non modélisés : écart spot/perp au moment de l'exécution, ADL / liquidation forcée sur mouvement extrême,
  risque de faillite ou de gel de la plateforme, fiscalité.
- Rien de tout cela n'est un conseil financier, et aucun rendement passé n'est garanti.
