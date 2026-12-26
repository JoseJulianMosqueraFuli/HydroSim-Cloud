"""Local, one-day-ahead teaching experiment on synthetic daily aggregates."""
from __future__ import annotations

from datetime import date
from itertools import groupby
from statistics import fmean, linear_regression


def evaluate(gold: list[dict]) -> dict:
    """Fit a trend on the first 75%. Compare with yesterday's observed value."""
    def series(row):
        return row["station_id"], row["reach"]

    results = []
    skipped = {"too_short": 0, "gaps": 0}
    ordered = sorted(gold, key=lambda r: (*series(r), r["day"]))
    for (station, reach), group in groupby(ordered, key=series):
        rows = list(group)
        if len(rows) < 8:
            skipped["too_short"] += 1
            continue
        days = [date.fromisoformat(r["day"]).toordinal() for r in rows]
        if any(b - a != 1 for a, b in zip(days, days[1:])):
            skipped["gaps"] += 1
            continue
        y = [row["mean_flow_cms"] for row in rows]
        split = 3 * len(rows) // 4
        slope, intercept = linear_regression(range(split), y[:split])
        test = range(split, len(rows))
        trend = fmean(abs(y[i] - (intercept + slope * i)) for i in test)
        baseline = fmean(abs(y[i] - y[i - 1]) for i in test)
        results.append({
            "station_id": station,
            "reach": reach,
            "origin": rows[0]["day"],
            "train_days": split,
            "test_from": rows[split]["day"],
            "test_days": len(test),
            "slope": slope,
            "intercept": intercept,
            "trend_mae_cms": round(trend, 6),
            "persistence_mae_cms": round(baseline, 6),
            "mean_shift_cms": round(fmean(y[split:]) - fmean(y[:split]), 6),
            "beats_baseline": round(trend, 6) < round(baseline, 6),
        })
    return {"is_engineering_result": False, "series": results, "skipped": skipped}
