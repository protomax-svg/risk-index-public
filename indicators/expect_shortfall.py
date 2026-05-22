# indicators/expected_shortfall.py
"""
Expected Shortfall (CVaR / ES) on log-returns.

What it measures:
- Average loss in the worst alpha fraction of returns (tail risk depth).
- A strong regime marker: "how bad are the bad moves".

Inputs:
- candles (OHLCV)

Output:
- "es": [(timestamp_ms, value), ...]

Convention:
- Returns ES as POSITIVE loss magnitude:
    es = - mean(worst_returns)
So higher ES => worse downside tail.
"""

from __future__ import annotations

import math
import bisect
from typing import Optional, Tuple, Dict, Any, List

from app.indicators.base import IndicatorBase


def _safe_log(x: float) -> float:
    return math.log(max(x, 1e-18))


class ExpectedShortfall(IndicatorBase):
    id = "expected_shortfall"
    display_name = "Expected Shortfall (ES/CVaR)"
    description = "Expected Shortfall on log-returns: average of worst alpha fraction (reported as positive loss)."
    required_inputs = [{"name": "candles", "timeframe": "1m"}]
    parameters = {"window": 600, "alpha": 0.05}
    output_series_defs = [{"id": "es", "label": "Expected Shortfall (loss)"}]

    def compute(
        self,
        candles,
        timeframe,
        liquidations=None,
        incremental: bool = False,
        last_state=None,
    ) -> Tuple[Dict[str, Any], Optional[dict]]:
        window = int(self.parameters.get("window", 600))
        alpha = float(self.parameters.get("alpha", 0.05))

        alpha = max(1e-6, min(alpha, 0.5))
        if window < 5 or len(candles) < window + 1:
            return ({}, None)

        times = [c["open_time"] for c in candles]
        closes = [float(c["close"]) for c in candles]
        rets = [_safe_log(closes[i]) - _safe_log(closes[i - 1]) for i in range(1, len(closes))]

        k = max(1, int(math.ceil(window * alpha)))
        out = []
        sorted_window: List[float] = []

        for j, value in enumerate(rets):
            bisect.insort(sorted_window, value)
            if j >= window:
                old = rets[j - window]
                old_index = bisect.bisect_left(sorted_window, old)
                if old_index < len(sorted_window):
                    del sorted_window[old_index]
            if j < window - 1:
                continue

            es = - (sum(sorted_window[:k]) / k)  # positive magnitude
            out.append((times[j + 1], es))

        return ({"es": out}, None)
