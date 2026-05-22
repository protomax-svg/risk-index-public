# indicators/returns_autocorr.py
"""
Autocorrelation of returns (rolling).

What it measures:
- Micro-structure regime:
  - positive autocorr => momentum-ish
  - negative autocorr => mean-reversion / bounce-ish

Inputs:
- candles (OHLCV)

Output:
- "acf": [(timestamp_ms, value), ...]

Notes:
- Computes Pearson corr between r_t and r_{t-lag} over window.
"""

from __future__ import annotations

import math
from typing import Optional, Tuple, Dict, Any, List

from app.indicators.base import IndicatorBase


def _safe_log(x: float) -> float:
    return math.log(max(x, 1e-18))


def _corr_from_sums(n: int, sx: float, sy: float, sx2: float, sy2: float, sxy: float) -> float:
    if n < 2:
        return 0.0
    vx = sx2 - (sx * sx) / n
    vy = sy2 - (sy * sy) / n
    if vx <= 1e-18 or vy <= 1e-18:
        return 0.0
    cov = sxy - (sx * sy) / n
    return cov / math.sqrt(vx * vy)


class ReturnsAutocorr(IndicatorBase):
    id = "returns_autocorr"
    display_name = "Returns Autocorrelation"
    description = "Rolling autocorrelation of log-returns at lag k."
    required_inputs = [{"name": "candles", "timeframe": "1m"}]
    parameters = {"window": 300, "lag": 1}
    output_series_defs = [{"id": "acf", "label": "Autocorr"}]

    def compute(
        self,
        candles,
        timeframe,
        liquidations=None,
        incremental: bool = False,
        last_state=None,
    ) -> Tuple[Dict[str, Any], Optional[dict]]:
        window = int(self.parameters.get("window", 300))
        lag = int(self.parameters.get("lag", 1))

        if window < lag + 2 or lag < 1:
            return ({}, None)
        if len(candles) < window + 1:
            return ({}, None)

        times = [c["open_time"] for c in candles]
        closes = [float(c["close"]) for c in candles]
        rets = [_safe_log(closes[i]) - _safe_log(closes[i - 1]) for i in range(1, len(closes))]

        pair_window = window - lag
        sx = sy = sx2 = sy2 = sxy = 0.0
        out = []
        for t in range(lag, len(rets)):
            x = rets[t]
            y = rets[t - lag]
            sx += x
            sy += y
            sx2 += x * x
            sy2 += y * y
            sxy += x * y

            if t >= lag + pair_window:
                old_x = rets[t - pair_window]
                old_y = rets[t - pair_window - lag]
                sx -= old_x
                sy -= old_y
                sx2 -= old_x * old_x
                sy2 -= old_y * old_y
                sxy -= old_x * old_y

            if t < window - 1:
                continue

            acf = _corr_from_sums(pair_window, sx, sy, sx2, sy2, sxy)
            j = t
            out.append((times[j + 1], acf))

        return ({"acf": out}, None)
