"""
Rolling separation diagnostics for regime indexes.

This module does not define or alter regime formulas. It evaluates whether an
already-computed index has recently separated future volatility and drawdown.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

WINDOW_DAYS: Tuple[int, ...] = (7, 30, 90)
FUTURE_HORIZON_OPTIONS: Tuple[int, ...] = (6, 12, 24, 48, 72)
DEFAULT_FUTURE_HORIZON = 24
DEFAULT_DIAGNOSTIC_WINDOW_DAYS = 30
DAY_MS = 24 * 60 * 60 * 1000

THRESHOLD_MODE_MANUAL = "Manual"
THRESHOLD_MODE_HISTORICAL = "Historical"
THRESHOLD_MODE_STRICT = "Strict"
THRESHOLD_MODE_EXTREME = "Extreme-only"

_MODE_PERCENTILES: Dict[str, Tuple[float, float]] = {
    THRESHOLD_MODE_HISTORICAL: (0.33, 0.67),
    THRESHOLD_MODE_STRICT: (0.25, 0.75),
    THRESHOLD_MODE_EXTREME: (0.20, 0.80),
}


@dataclass(frozen=True)
class SeparationSummary:
    window_days: int
    confidence: str
    rv_spread: Optional[float]
    dd_spread: Optional[float]
    high_freq: float
    low_freq: float
    n_high: int
    n_low: int
    n_total: int
    reliable: bool
    reason: str = ""


@dataclass(frozen=True)
class LocalSeparationSummary:
    window_days: int
    split_type: str
    rv_spread: Optional[float]
    dd_spread: Optional[float]
    n_upper: int
    n_lower: int
    n_total: int
    reliable: bool
    center: Optional[float] = None
    local_low: Optional[float] = None
    local_high: Optional[float] = None


@dataclass(frozen=True)
class LocalSeparationPoint:
    timestamp_ms: int
    rv_spread: Optional[float]
    dd_spread: Optional[float]
    split_type: str
    n_upper: int
    n_lower: int
    reliable: bool


@dataclass(frozen=True)
class SeparationChartPoint:
    timestamp_ms: int
    rv_spread: Optional[float]
    dd_spread: Optional[float]
    high_freq: float


@dataclass(frozen=True)
class SeparationReport:
    horizon_candles: int
    latest_sample_time_ms: Optional[int]
    summaries: Dict[int, SeparationSummary] = field(default_factory=dict)
    local_summaries: Dict[int, LocalSeparationSummary] = field(default_factory=dict)
    chart_series: Dict[int, List[SeparationChartPoint]] = field(default_factory=dict)
    threshold_decision: Optional["ThresholdDecision"] = None


@dataclass(frozen=True)
class ThresholdDecision:
    mode: str
    low_threshold: float
    high_threshold: float
    confidence: str
    reliable: bool
    diagnostic_window_days: int
    reason: str = ""


@dataclass(frozen=True)
class _Sample:
    timestamp_ms: int
    index_value: float
    future_rv: float
    future_dd: float
    zone: int


def _ts_ms(value: Any) -> int:
    timestamp = int(value) if value is not None else 0
    return timestamp * 1000 if timestamp < 1_000_000_000_000 else timestamp


def _as_float(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except Exception:
        return None
    return result if math.isfinite(result) else None


def _mean(values: Iterable[float]) -> Optional[float]:
    total = 0.0
    count = 0
    for value in values:
        total += value
        count += 1
    if count <= 0:
        return None
    return total / count


def _clean_index_values(index_points: List[Tuple[int, float]]) -> List[float]:
    values: List[float] = []
    for _, value in index_points:
        numeric = _as_float(value)
        if numeric is not None:
            values.append(max(0.0, min(1.0, numeric)))
    values.sort()
    return values


def _percentile(sorted_values: List[float], percentile: float) -> Optional[float]:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = max(0.0, min(1.0, percentile)) * (len(sorted_values) - 1)
    lower_index = int(math.floor(position))
    upper_index = int(math.ceil(position))
    if lower_index == upper_index:
        return sorted_values[lower_index]
    fraction = position - lower_index
    return sorted_values[lower_index] + (sorted_values[upper_index] - sorted_values[lower_index]) * fraction


def _historical_thresholds(
    index_points: List[Tuple[int, float]],
    mode: str,
) -> Optional[Tuple[float, float]]:
    percentiles = _MODE_PERCENTILES.get(mode)
    if percentiles is None:
        return None
    values = _clean_index_values(index_points)
    if len(values) < 30:
        return None
    low = _percentile(values, percentiles[0])
    high = _percentile(values, percentiles[1])
    if low is None or high is None or low >= high:
        return None
    return (max(0.0, min(1.0, low)), max(0.0, min(1.0, high)))


def _align_index_to_candles(
    candles: List[Dict[str, Any]],
    index_points: List[Tuple[int, float]],
) -> List[Optional[float]]:
    cleaned: List[Tuple[int, float]] = []
    for timestamp, value in index_points:
        numeric = _as_float(value)
        if numeric is not None:
            cleaned.append((_ts_ms(timestamp), numeric))
    cleaned.sort(key=lambda item: item[0])

    aligned: List[Optional[float]] = []
    point_index = 0
    last_value: Optional[float] = None
    for candle in candles:
        candle_time = _ts_ms(candle.get("open_time"))
        while point_index < len(cleaned) and cleaned[point_index][0] <= candle_time:
            last_value = cleaned[point_index][1]
            point_index += 1
        aligned.append(last_value)
    return aligned


def _future_rv_from_prefix(
    prefix_count: List[int],
    prefix_sum: List[float],
    prefix_sumsq: List[float],
    start_index: int,
    end_index: int,
) -> Optional[float]:
    count = prefix_count[end_index + 1] - prefix_count[start_index]
    expected = end_index - start_index + 1
    if count != expected or count <= 1:
        return None
    total = prefix_sum[end_index + 1] - prefix_sum[start_index]
    total_sq = prefix_sumsq[end_index + 1] - prefix_sumsq[start_index]
    mean = total / count
    variance = (total_sq / count) - (mean * mean)
    return math.sqrt(max(0.0, variance))


def _future_max_drawdown(closes: List[Optional[float]], index: int, horizon: int) -> Optional[float]:
    start_close = closes[index]
    if start_close is None or start_close <= 0.0:
        return None

    peak = start_close
    max_drawdown = 0.0
    for future_index in range(index + 1, index + horizon + 1):
        close = closes[future_index]
        if close is None or close <= 0.0:
            return None
        peak = max(peak, close)
        drawdown = (close / peak) - 1.0
        max_drawdown = min(max_drawdown, drawdown)
    return max_drawdown


def _build_samples(
    candles: List[Dict[str, Any]],
    index_points: List[Tuple[int, float]],
    low_threshold: float,
    high_threshold: float,
    horizon_candles: int,
) -> List[_Sample]:
    if len(candles) <= horizon_candles + 1 or not index_points:
        return []

    aligned_index = _align_index_to_candles(candles, index_points)
    closes = [_as_float(candle.get("close")) for candle in candles]

    returns = [0.0] * len(candles)
    return_valid = [0] * len(candles)
    for index in range(1, len(candles)):
        prev_close = closes[index - 1]
        close = closes[index]
        if prev_close is None or close is None or prev_close <= 0.0 or close <= 0.0:
            continue
        returns[index] = math.log(close / prev_close)
        return_valid[index] = 1

    prefix_count = [0]
    prefix_sum = [0.0]
    prefix_sumsq = [0.0]
    for valid, value in zip(return_valid, returns):
        prefix_count.append(prefix_count[-1] + valid)
        prefix_sum.append(prefix_sum[-1] + (value if valid else 0.0))
        prefix_sumsq.append(prefix_sumsq[-1] + ((value * value) if valid else 0.0))

    samples: List[_Sample] = []
    last_signal_index = len(candles) - horizon_candles - 1
    for index in range(0, last_signal_index + 1):
        index_value = aligned_index[index]
        if index_value is None or not math.isfinite(index_value):
            continue

        future_rv = _future_rv_from_prefix(
            prefix_count,
            prefix_sum,
            prefix_sumsq,
            index + 1,
            index + horizon_candles,
        )
        if future_rv is None:
            continue

        future_dd = _future_max_drawdown(closes, index, horizon_candles)
        if future_dd is None:
            continue

        if index_value > high_threshold:
            zone = 1
        elif index_value < low_threshold:
            zone = -1
        else:
            zone = 0

        samples.append(
            _Sample(
                timestamp_ms=_ts_ms(candles[index].get("open_time")),
                index_value=index_value,
                future_rv=future_rv,
                future_dd=future_dd,
                zone=zone,
            )
        )
    return samples


def _minimum_group_size(total: int) -> int:
    if total <= 0:
        return 5
    return max(5, min(20, math.ceil(total * 0.03)))


def _classify_summary(
    rv_spread: Optional[float],
    dd_spread: Optional[float],
    avg_rv: float,
    avg_abs_dd: float,
    high_freq: float,
    low_freq: float,
    reliable: bool,
) -> Tuple[str, str]:
    if not reliable:
        return ("Weak", "small sample")
    if avg_rv <= 1e-12:
        return ("Weak", "compressed volatility")
    if rv_spread is None or dd_spread is None:
        return ("Weak", "missing high/low zone")
    if high_freq < 0.02:
        return ("Weak", "rare high zone")

    rv_clear = rv_spread > max(1e-12, avg_rv * 0.10)
    rv_positive = rv_spread > max(1e-12, avg_rv * 0.03)
    dd_clear = dd_spread < -max(1e-8, avg_abs_dd * 0.10)
    dd_not_bad = dd_spread <= max(1e-8, avg_abs_dd * 0.03)
    balanced_zone_mix = high_freq <= 0.80 and low_freq >= 0.03

    if rv_clear and dd_clear and balanced_zone_mix:
        return ("Strong", "")
    if rv_positive and dd_not_bad:
        return ("Medium", "")
    return ("Weak", "weak spread")


def _summarize_samples(samples: List[_Sample], window_days: int) -> SeparationSummary:
    if not samples:
        return SeparationSummary(
            window_days=window_days,
            confidence="Weak",
            rv_spread=None,
            dd_spread=None,
            high_freq=0.0,
            low_freq=0.0,
            n_high=0,
            n_low=0,
            n_total=0,
            reliable=False,
            reason="no samples",
        )

    latest_time = samples[-1].timestamp_ms
    cutoff = latest_time - (window_days * DAY_MS)
    window_samples = [sample for sample in samples if sample.timestamp_ms >= cutoff]
    total = len(window_samples)
    if total <= 0:
        return SeparationSummary(
            window_days=window_days,
            confidence="Weak",
            rv_spread=None,
            dd_spread=None,
            high_freq=0.0,
            low_freq=0.0,
            n_high=0,
            n_low=0,
            n_total=0,
            reliable=False,
            reason="no samples",
        )

    high_samples = [sample for sample in window_samples if sample.zone == 1]
    low_samples = [sample for sample in window_samples if sample.zone == -1]
    n_high = len(high_samples)
    n_low = len(low_samples)
    high_freq = n_high / total
    low_freq = n_low / total

    high_rv = _mean(sample.future_rv for sample in high_samples)
    low_rv = _mean(sample.future_rv for sample in low_samples)
    high_dd = _mean(sample.future_dd for sample in high_samples)
    low_dd = _mean(sample.future_dd for sample in low_samples)
    rv_spread = (high_rv - low_rv) if high_rv is not None and low_rv is not None else None
    dd_spread = (high_dd - low_dd) if high_dd is not None and low_dd is not None else None

    avg_rv = _mean(sample.future_rv for sample in window_samples) or 0.0
    avg_abs_dd = _mean(abs(sample.future_dd) for sample in window_samples) or 0.0
    reliable = n_high >= _minimum_group_size(total) and n_low >= _minimum_group_size(total)
    confidence, reason = _classify_summary(
        rv_spread,
        dd_spread,
        avg_rv,
        avg_abs_dd,
        high_freq,
        low_freq,
        reliable,
    )

    return SeparationSummary(
        window_days=window_days,
        confidence=confidence,
        rv_spread=rv_spread,
        dd_spread=dd_spread,
        high_freq=high_freq,
        low_freq=low_freq,
        n_high=n_high,
        n_low=n_low,
        n_total=total,
        reliable=reliable,
        reason=reason,
    )


def _window_samples(samples: List[_Sample], window_days: int) -> List[_Sample]:
    if not samples:
        return []
    latest_time = samples[-1].timestamp_ms
    cutoff = latest_time - (window_days * DAY_MS)
    return [sample for sample in samples if sample.timestamp_ms >= cutoff]


def _spread_from_groups(
    upper_samples: List[_Sample],
    lower_samples: List[_Sample],
) -> Tuple[Optional[float], Optional[float]]:
    upper_rv = _mean(sample.future_rv for sample in upper_samples)
    lower_rv = _mean(sample.future_rv for sample in lower_samples)
    upper_dd = _mean(sample.future_dd for sample in upper_samples)
    lower_dd = _mean(sample.future_dd for sample in lower_samples)
    rv_spread = (upper_rv - lower_rv) if upper_rv is not None and lower_rv is not None else None
    dd_spread = (upper_dd - lower_dd) if upper_dd is not None and lower_dd is not None else None
    return (rv_spread, dd_spread)


def _empty_local_summary(window_days: int, split_type: str = "median") -> LocalSeparationSummary:
    return LocalSeparationSummary(
        window_days=window_days,
        split_type=split_type,
        rv_spread=None,
        dd_spread=None,
        n_upper=0,
        n_lower=0,
        n_total=0,
        reliable=False,
    )


def _summarize_local_samples(samples: List[_Sample], window_days: int) -> LocalSeparationSummary:
    window_samples = _window_samples(samples, window_days)
    total = len(window_samples)
    if total <= 1:
        return _empty_local_summary(window_days)

    sorted_values = sorted(sample.index_value for sample in window_samples)
    min_group_size = _minimum_group_size(total)

    local_low = _percentile(sorted_values, 0.33)
    local_high = _percentile(sorted_values, 0.67)
    if local_low is not None and local_high is not None and local_low < local_high:
        upper = [sample for sample in window_samples if sample.index_value >= local_high]
        lower = [sample for sample in window_samples if sample.index_value <= local_low]
        rv_spread, dd_spread = _spread_from_groups(upper, lower)
        reliable = len(upper) >= min_group_size and len(lower) >= min_group_size
        if reliable:
            return LocalSeparationSummary(
                window_days=window_days,
                split_type="tercile",
                rv_spread=rv_spread,
                dd_spread=dd_spread,
                n_upper=len(upper),
                n_lower=len(lower),
                n_total=total,
                reliable=True,
                local_low=local_low,
                local_high=local_high,
            )

    center = _percentile(sorted_values, 0.50)
    if center is None:
        return _empty_local_summary(window_days)

    upper = [sample for sample in window_samples if sample.index_value > center]
    lower = [sample for sample in window_samples if sample.index_value <= center]
    rv_spread, dd_spread = _spread_from_groups(upper, lower)
    reliable = len(upper) >= min_group_size and len(lower) >= min_group_size
    return LocalSeparationSummary(
        window_days=window_days,
        split_type="median",
        rv_spread=rv_spread,
        dd_spread=dd_spread,
        n_upper=len(upper),
        n_lower=len(lower),
        n_total=total,
        reliable=reliable,
        center=center,
        local_low=local_low,
        local_high=local_high,
    )


class _Fenwick:
    def __init__(self, size: int):
        self.size = size
        self.counts = [0] * (size + 1)
        self.rv_sums = [0.0] * (size + 1)
        self.dd_sums = [0.0] * (size + 1)

    def add(self, index: int, count_delta: int, rv_delta: float, dd_delta: float) -> None:
        while index <= self.size:
            self.counts[index] += count_delta
            self.rv_sums[index] += rv_delta
            self.dd_sums[index] += dd_delta
            index += index & -index

    def prefix(self, index: int) -> Tuple[int, float, float]:
        count = 0
        rv_sum = 0.0
        dd_sum = 0.0
        index = min(max(index, 0), self.size)
        while index > 0:
            count += self.counts[index]
            rv_sum += self.rv_sums[index]
            dd_sum += self.dd_sums[index]
            index -= index & -index
        return (count, rv_sum, dd_sum)

    def total(self) -> Tuple[int, float, float]:
        return self.prefix(self.size)

    def kth_index(self, target_count: int) -> int:
        target = max(1, int(target_count))
        index = 0
        bit = 1 << (self.size.bit_length() - 1)
        while bit:
            next_index = index + bit
            if next_index <= self.size and self.counts[next_index] < target:
                target -= self.counts[next_index]
                index = next_index
            bit >>= 1
        return min(index + 1, self.size)


def _range_stats(tree: _Fenwick, start_index: int, end_index: int) -> Tuple[int, float, float]:
    if end_index < start_index:
        return (0, 0.0, 0.0)
    end_count, end_rv, end_dd = tree.prefix(end_index)
    prev_count, prev_rv, prev_dd = tree.prefix(start_index - 1)
    return (end_count - prev_count, end_rv - prev_rv, end_dd - prev_dd)


def _spread_from_stats(
    upper_stats: Tuple[int, float, float],
    lower_stats: Tuple[int, float, float],
) -> Tuple[Optional[float], Optional[float]]:
    upper_count, upper_rv_sum, upper_dd_sum = upper_stats
    lower_count, lower_rv_sum, lower_dd_sum = lower_stats
    if upper_count <= 0 or lower_count <= 0:
        return (None, None)
    return (
        (upper_rv_sum / upper_count) - (lower_rv_sum / lower_count),
        (upper_dd_sum / upper_count) - (lower_dd_sum / lower_count),
    )


def calculate_local_relative_series(
    candles: List[Dict[str, Any]],
    index_points: List[Tuple[int, float]],
    horizon_candles: int,
    window_days: int = 7,
) -> List[LocalSeparationPoint]:
    horizon = max(1, int(horizon_candles))
    samples = _build_samples(candles, index_points, 0.0, 1.0, horizon)
    if not samples:
        return []

    unique_values = sorted({sample.index_value for sample in samples})
    value_to_index = {value: index + 1 for index, value in enumerate(unique_values)}
    tree = _Fenwick(len(unique_values))
    active: Deque[_Sample] = deque()
    window_ms = max(1, int(window_days)) * DAY_MS
    output: List[LocalSeparationPoint] = []

    def add_sample(sample: _Sample) -> None:
        active.append(sample)
        tree.add(
            value_to_index[sample.index_value],
            1,
            sample.future_rv,
            sample.future_dd,
        )

    def remove_old(cutoff_ms: int) -> None:
        while active and active[0].timestamp_ms < cutoff_ms:
            old = active.popleft()
            tree.add(
                value_to_index[old.index_value],
                -1,
                -old.future_rv,
                -old.future_dd,
            )

    for sample in samples:
        add_sample(sample)
        remove_old(sample.timestamp_ms - window_ms)

        total_count, _, _ = tree.total()
        if total_count <= 1:
            output.append(
                LocalSeparationPoint(sample.timestamp_ms, None, None, "median", 0, 0, False)
            )
            continue

        min_group_size = _minimum_group_size(total_count)
        low_index = tree.kth_index(math.ceil(total_count * 0.33))
        high_index = tree.kth_index(math.ceil(total_count * 0.67))
        lower_stats = tree.prefix(low_index)
        upper_stats = _range_stats(tree, high_index, tree.size)
        rv_spread, dd_spread = _spread_from_stats(upper_stats, lower_stats)
        reliable = upper_stats[0] >= min_group_size and lower_stats[0] >= min_group_size

        split_type = "tercile"
        if not reliable:
            median_index = tree.kth_index(math.ceil(total_count * 0.50))
            lower_stats = tree.prefix(median_index)
            upper_stats = _range_stats(tree, median_index + 1, tree.size)
            rv_spread, dd_spread = _spread_from_stats(upper_stats, lower_stats)
            reliable = upper_stats[0] >= min_group_size and lower_stats[0] >= min_group_size
            split_type = "median"

        output.append(
            LocalSeparationPoint(
                timestamp_ms=sample.timestamp_ms,
                rv_spread=rv_spread,
                dd_spread=dd_spread,
                split_type=split_type,
                n_upper=upper_stats[0],
                n_lower=lower_stats[0],
                reliable=reliable,
            )
        )
    return output


def _downsample_chart(points: List[SeparationChartPoint], max_points: int) -> List[SeparationChartPoint]:
    if max_points <= 0:
        return []
    if len(points) <= max_points:
        return points
    stride = max(1, math.ceil(len(points) / max_points))
    sampled = points[::stride]
    if sampled and sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled


def _rolling_chart_series(
    samples: List[_Sample],
    window_days: int,
    max_points: int,
) -> List[SeparationChartPoint]:
    window_ms = window_days * DAY_MS
    active: Deque[_Sample] = deque()
    total_count = 0
    high_count = 0
    low_count = 0
    high_rv_sum = 0.0
    low_rv_sum = 0.0
    high_dd_sum = 0.0
    low_dd_sum = 0.0

    def add(sample: _Sample) -> None:
        nonlocal total_count, high_count, low_count, high_rv_sum, low_rv_sum, high_dd_sum, low_dd_sum
        active.append(sample)
        total_count += 1
        if sample.zone == 1:
            high_count += 1
            high_rv_sum += sample.future_rv
            high_dd_sum += sample.future_dd
        elif sample.zone == -1:
            low_count += 1
            low_rv_sum += sample.future_rv
            low_dd_sum += sample.future_dd

    def remove_old(cutoff: int) -> None:
        nonlocal total_count, high_count, low_count, high_rv_sum, low_rv_sum, high_dd_sum, low_dd_sum
        while active and active[0].timestamp_ms < cutoff:
            sample = active.popleft()
            total_count -= 1
            if sample.zone == 1:
                high_count -= 1
                high_rv_sum -= sample.future_rv
                high_dd_sum -= sample.future_dd
            elif sample.zone == -1:
                low_count -= 1
                low_rv_sum -= sample.future_rv
                low_dd_sum -= sample.future_dd

    points: List[SeparationChartPoint] = []
    for sample in samples:
        add(sample)
        remove_old(sample.timestamp_ms - window_ms)

        rv_spread: Optional[float] = None
        dd_spread: Optional[float] = None
        if high_count > 0 and low_count > 0:
            rv_spread = (high_rv_sum / high_count) - (low_rv_sum / low_count)
            dd_spread = (high_dd_sum / high_count) - (low_dd_sum / low_count)
        high_freq = (high_count / total_count) if total_count > 0 else 0.0
        points.append(
            SeparationChartPoint(
                timestamp_ms=sample.timestamp_ms,
                rv_spread=rv_spread,
                dd_spread=dd_spread,
                high_freq=high_freq,
            )
        )
    return _downsample_chart(points, max_points)


def calculate_index_separation(
    candles: List[Dict[str, Any]],
    index_points: List[Tuple[int, float]],
    low_threshold: float,
    high_threshold: float,
    horizon_candles: int = DEFAULT_FUTURE_HORIZON,
    window_days: Tuple[int, ...] = WINDOW_DAYS,
    max_chart_points: int = 1500,
    threshold_decision: Optional[ThresholdDecision] = None,
) -> SeparationReport:
    horizon = max(1, int(horizon_candles))
    samples = _build_samples(candles, index_points, low_threshold, high_threshold, horizon)
    summaries = {days: _summarize_samples(samples, days) for days in window_days}
    local_summaries = {days: _summarize_local_samples(samples, days) for days in window_days}
    chart_series = {
        days: _rolling_chart_series(samples, days, max_chart_points)
        for days in window_days
    }
    latest_sample_time = samples[-1].timestamp_ms if samples else None
    return SeparationReport(
        horizon_candles=horizon,
        latest_sample_time_ms=latest_sample_time,
        summaries=summaries,
        local_summaries=local_summaries,
        chart_series=chart_series,
        threshold_decision=threshold_decision,
    )


def _is_very_weak(summary: SeparationSummary) -> bool:
    if summary.reason in {"compressed volatility", "rare high zone", "missing high/low zone"}:
        return True
    if summary.rv_spread is None or summary.dd_spread is None:
        return True
    if summary.rv_spread <= 0.0:
        return True
    if summary.dd_spread >= 0.0:
        return True
    if summary.high_freq < 0.02 or summary.low_freq < 0.02:
        return True
    return False


def decide_adaptive_thresholds(
    candles: List[Dict[str, Any]],
    index_points: List[Tuple[int, float]],
    manual_low: float,
    manual_high: float,
    adaptive_enabled: bool,
    diagnostic_window_days: int = DEFAULT_DIAGNOSTIC_WINDOW_DAYS,
    horizon_candles: int = DEFAULT_FUTURE_HORIZON,
) -> ThresholdDecision:
    manual_low = max(0.0, min(1.0, float(manual_low)))
    manual_high = max(0.0, min(1.0, float(manual_high)))
    if manual_low >= manual_high:
        manual_low, manual_high = (0.35, 0.65)

    diagnostic_window = int(diagnostic_window_days)
    if diagnostic_window not in WINDOW_DAYS:
        diagnostic_window = DEFAULT_DIAGNOSTIC_WINDOW_DAYS

    if not adaptive_enabled:
        return ThresholdDecision(
            mode=THRESHOLD_MODE_MANUAL,
            low_threshold=manual_low,
            high_threshold=manual_high,
            confidence="Manual",
            reliable=True,
            diagnostic_window_days=diagnostic_window,
        )

    historical_thresholds = _historical_thresholds(index_points, THRESHOLD_MODE_HISTORICAL)
    if historical_thresholds is None:
        return ThresholdDecision(
            mode=THRESHOLD_MODE_MANUAL,
            low_threshold=manual_low,
            high_threshold=manual_high,
            confidence="Weak",
            reliable=False,
            diagnostic_window_days=diagnostic_window,
            reason="not enough history",
        )

    historical_low, historical_high = historical_thresholds
    baseline_report = calculate_index_separation(
        candles,
        index_points,
        historical_low,
        historical_high,
        horizon_candles=horizon_candles,
        window_days=(diagnostic_window,),
        max_chart_points=0,
    )
    summary = baseline_report.summaries.get(diagnostic_window)
    if summary is None:
        return ThresholdDecision(
            mode=THRESHOLD_MODE_HISTORICAL,
            low_threshold=historical_low,
            high_threshold=historical_high,
            confidence="Weak",
            reliable=False,
            diagnostic_window_days=diagnostic_window,
            reason="no diagnostic sample",
        )

    if not summary.reliable:
        return ThresholdDecision(
            mode=THRESHOLD_MODE_HISTORICAL,
            low_threshold=historical_low,
            high_threshold=historical_high,
            confidence=summary.confidence,
            reliable=False,
            diagnostic_window_days=diagnostic_window,
            reason=summary.reason or "small sample",
        )

    if summary.confidence in {"Strong", "Medium"}:
        return ThresholdDecision(
            mode=THRESHOLD_MODE_HISTORICAL,
            low_threshold=historical_low,
            high_threshold=historical_high,
            confidence=summary.confidence,
            reliable=True,
            diagnostic_window_days=diagnostic_window,
            reason=summary.reason,
        )

    target_mode = THRESHOLD_MODE_EXTREME if _is_very_weak(summary) else THRESHOLD_MODE_STRICT
    target_thresholds = _historical_thresholds(index_points, target_mode) or historical_thresholds
    return ThresholdDecision(
        mode=target_mode,
        low_threshold=target_thresholds[0],
        high_threshold=target_thresholds[1],
        confidence=summary.confidence,
        reliable=True,
        diagnostic_window_days=diagnostic_window,
        reason=summary.reason,
    )
