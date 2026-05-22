# indicators/volatility_regime_ratio.py
"""
Volatility Regime Ratio: RV_short / RV_long on log-returns.

What it measures:
- How "hot" current volatility is vs baseline.
- >1 => volatility picked up (regime shift to turbulent)
- <1 => volatility cooled down (regime shift to calm)

Inputs:
- candles (OHLCV)

Output:
- "ratio": [(timestamp_ms, value), ...]

Notes:
- Uses rolling standard deviation of log returns.
- Timestamps align to the candle at the end of the window.
"""

from __future__ import annotations

import math
from typing import Optional, Tuple, Dict, Any, List

from app.indicators.base import IndicatorBase


def _safe_log(x: float) -> float:
    return math.log(max(x, 1e-18))


def _rolling_std_from_sums(n: int, total: float, total_sq: float) -> float:
    if n < 2:
        return 0.0
    var = (total_sq - (total * total) / n) / (n - 1)
    return math.sqrt(max(var, 0.0))


class VolatilityRegimeRatio(IndicatorBase):
    id = "vol_regime_ratio"
    display_name = "Volatility Regime Ratio (RV short/long)"
    description = "Realized volatility ratio: short window RV divided by long window RV (log-returns)."
    required_inputs = [{"name": "candles", "timeframe": "1m"}]
    parameters = {"short_window": 60, "long_window": 600}
    output_series_defs = [{"id": "ratio", "label": "RV short / RV long"}]

    def compute(
        self,
        candles,
        timeframe,
        liquidations=None,
        incremental: bool = False,
        last_state=None,
    ) -> Tuple[Dict[str, Any], Optional[dict]]:
        short_w = int(self.parameters.get("short_window", 60))
        long_w = int(self.parameters.get("long_window", 600))

        if long_w < 2 or short_w < 2:
            return ({}, None)
        if short_w > long_w:
            # keep sensible by swapping
            short_w, long_w = long_w, short_w

        if len(candles) < long_w + 1:
            return ({}, None)

        times = [c["open_time"] for c in candles]
        closes = [float(c["close"]) for c in candles]

        # log returns r[i] corresponds to move from close[i-1] -> close[i]
        rets = [_safe_log(closes[i]) - _safe_log(closes[i - 1]) for i in range(1, len(closes))]

        out = []
        short_sum = short_sq = 0.0
        long_sum = long_sq = 0.0

        for j, value in enumerate(rets):
            short_sum += value
            short_sq += value * value
            long_sum += value
            long_sq += value * value

            if j >= short_w:
                old = rets[j - short_w]
                short_sum -= old
                short_sq -= old * old
            if j >= long_w:
                old = rets[j - long_w]
                long_sum -= old
                long_sq -= old * old

            if j < long_w - 1:
                continue

            rv_s = _rolling_std_from_sums(short_w, short_sum, short_sq)
            rv_l = _rolling_std_from_sums(long_w, long_sum, long_sq)
            ratio = (rv_s / rv_l) if rv_l > 0 else 0.0
            out.append((times[j + 1], ratio))

        return ({"ratio": out}, None)
