# indicators/realized_skewness.py
"""
Realized Skewness (rolling) on log-returns.

What it measures:
- Directional tail bias: negative skew often appears in panic/liquidation regimes.

Inputs:
- candles (OHLCV)

Output:
- "skew": [(timestamp_ms, value), ...]

Notes:
- Uses sample skewness:
    skew = (1/n) * sum(((r - mean)/std)^3)
- If std ~ 0 => skew = 0
"""

from __future__ import annotations

import math
from typing import Optional, Tuple, Dict, Any, List

from app.indicators.base import IndicatorBase


def _safe_log(x: float) -> float:
    return math.log(max(x, 1e-18))


class RealizedSkewness(IndicatorBase):
    id = "real_skewness"
    display_name = "Realized Skewness"
    description = "Rolling skewness of log-returns."
    required_inputs = [{"name": "candles", "timeframe": "1m"}]
    parameters = {"window": 300}
    output_series_defs = [{"id": "skew", "label": "Skewness"}]

    def compute(
        self,
        candles,
        timeframe,
        liquidations=None,
        incremental: bool = False,
        last_state=None,
    ) -> Tuple[Dict[str, Any], Optional[dict]]:
        window = int(self.parameters.get("window", 300))
        if window < 3 or len(candles) < window + 1:
            return ({}, None)

        times = [c["open_time"] for c in candles]
        closes = [float(c["close"]) for c in candles]
        rets = [_safe_log(closes[i]) - _safe_log(closes[i - 1]) for i in range(1, len(closes))]

        out = []
        s1 = s2 = s3 = 0.0
        for j, value in enumerate(rets):
            s1 += value
            s2 += value * value
            s3 += value * value * value
            if j >= window:
                old = rets[j - window]
                s1 -= old
                s2 -= old * old
                s3 -= old * old * old
            if j < window - 1:
                continue

            n = float(window)
            mean = s1 / n
            centered_2 = s2 - n * mean * mean
            if centered_2 <= 1e-18:
                skew = 0.0
            else:
                sample_std = math.sqrt(centered_2 / (n - 1.0))
                centered_3 = s3 - 3.0 * mean * s2 + 3.0 * mean * mean * s1 - n * mean * mean * mean
                skew = centered_3 / (n * sample_std * sample_std * sample_std)
            out.append((times[j + 1], skew))

        return ({"skew": out}, None)
