# Synthetic sample

`synthetic-seed42.csv`: 1500 one-minute bars, UTC open timestamps beginning 2024-01-01. Generated locally using the Gaussian/sine demo generator v1 and Python Random seed 42. Prices are artificial, rounded to 5 decimals, and are **not EUR/USD, Quotex, OTC, or any genuine market history**. The one-minute interval is a test convention. This dataset is only for checking the software workflow.

Reproduce on the same Python/runtime family with:

```powershell
python -m sniper sample --out data/reproduced.csv --seed 42
```

The JSON/HTML example reports retain the exact CSV SHA-256 so the input can be matched even across runtime differences.
