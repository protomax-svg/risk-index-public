#!/usr/bin/env python3
"""Localhost-only MarketMetrics dashboard.

Serves a minimal browser UI, reads candles from ./marketmetrics.db, computes the
Risk Index from the existing indicator modules, and runs candle catch-up/polling
for the selected symbol in the background.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import socket
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Type
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.indicators import discover_indicators
from app.indicators.base import IndicatorBase, IndicatorSeriesInput, OutputSeries
from app.ingestion.candle_service import CandleIngestionService
from app.regime_weights import (
    REGIME_INDICATOR_ID,
    get_default_indicator_weight_config,
    get_indicator_weight_config,
    is_weight_controlled_indicator,
)
from app.storage.db import CANDLE_TABLES, Database

logger = logging.getLogger("marketmetrics.localhost")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8050
DEFAULT_SYMBOL = "BTCUSDT"
DEFAULT_TIMEFRAME = "5m"
DEFAULT_LIMIT = 1500
MAX_VISIBLE_CANDLES = 5000
PERCENTILE_WINDOW_DAYS = 200
PERCENTILE_WINDOW_MS = PERCENTILE_WINDOW_DAYS * 24 * 60 * 60 * 1000
PERCENTILE_BINS = 10_000
POLL_INTERVAL_SEC = 30.0

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


def _utc_iso(ms: Optional[int]) -> Optional[str]:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def _safe_symbol(value: str) -> str:
    symbol = "".join(ch for ch in (value or "").upper() if ch.isalnum())
    return symbol or DEFAULT_SYMBOL


def _safe_timeframe(value: str) -> str:
    return value if value in CANDLE_TABLES else DEFAULT_TIMEFRAME


def _safe_limit(value: Any) -> Optional[int]:
    if str(value).strip().lower() == "all":
        return None
    try:
        limit = int(value)
    except Exception:
        limit = DEFAULT_LIMIT
    return max(100, min(MAX_VISIBLE_CANDLES, limit))


def _finite_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        numeric = float(value)
    except Exception:
        return None
    return numeric if math.isfinite(numeric) else None


def _is_finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value)


def _rolling_regime_thresholds(
    candles: List[Dict[str, Any]],
    regime_values: List[Optional[float]],
) -> Tuple[List[Optional[float]], List[Optional[float]], List[int]]:
    top_tertile: List[Optional[float]] = []
    p90: List[Optional[float]] = []
    zones: List[int] = []
    window: deque[Tuple[int, int]] = deque()
    tree = [0] * (PERCENTILE_BINS + 2)
    total = 0

    def value_to_bin(value: float) -> int:
        return max(0, min(PERCENTILE_BINS, int(round(value * PERCENTILE_BINS))))

    def bin_to_value(bin_index: int) -> float:
        return bin_index / PERCENTILE_BINS

    def add(bin_index: int, delta: int) -> None:
        index = bin_index + 1
        while index < len(tree):
            tree[index] += delta
            index += index & -index

    def quantile(percentile: float) -> Optional[float]:
        if total <= 0:
            return None
        target = max(1, min(total, math.ceil(total * percentile)))
        index = 0
        bit = 1 << (len(tree).bit_length() - 1)
        while bit:
            next_index = index + bit
            if next_index < len(tree) and tree[next_index] < target:
                index = next_index
                target -= tree[next_index]
            bit >>= 1
        return bin_to_value(max(0, min(PERCENTILE_BINS, index)))

    for candle, regime in zip(candles, regime_values):
        timestamp = int(candle["open_time"])
        cutoff = timestamp - PERCENTILE_WINDOW_MS
        while window and window[0][0] < cutoff:
            _, old_bin = window.popleft()
            add(old_bin, -1)
            total -= 1

        if _is_finite(regime):
            current_bin = value_to_bin(float(regime))
            window.append((timestamp, current_bin))
            add(current_bin, 1)
            total += 1

        tertile_value = quantile(2.0 / 3.0)
        p90_value = quantile(0.90)
        top_tertile.append(tertile_value)
        p90.append(p90_value)

        if _is_finite(regime) and p90_value is not None and float(regime) >= p90_value:
            zones.append(2)
        elif _is_finite(regime) and tertile_value is not None and float(regime) >= tertile_value:
            zones.append(1)
        else:
            zones.append(0)

    return top_tertile, p90, zones


def _discover_indicator_classes() -> Tuple[Dict[str, Type[IndicatorBase]], List[str]]:
    classes, errors = discover_indicators(
        str(ROOT / "indicators"),
        "",
        str(ROOT / "indicators" / "composite"),
        reload_plugins=False,
    )
    return ({indicator.id: indicator for indicator in classes}, errors)


def _base_config() -> Dict[str, Any]:
    return {
        "regime_weight_config": get_default_indicator_weight_config(REGIME_INDICATOR_ID),
    }


def _get_indicator_parameters(
    config: Dict[str, Any],
    indicator_id: str,
    cls: Type[IndicatorBase],
) -> Dict[str, Any]:
    parameters = cls.get_default_parameters()
    if is_weight_controlled_indicator(indicator_id):
        weight_config = get_indicator_weight_config(config, indicator_id)
        parameters["block_weights"] = weight_config["blocks"]
        parameters["component_weights"] = weight_config["components"]
    return parameters


def _compute_indicator_series(
    indicator_classes: Dict[str, Type[IndicatorBase]],
    config: Dict[str, Any],
    indicator_id: str,
    candles: List[Dict[str, Any]],
    timeframe: str,
    computed_cache: Optional[Dict[str, OutputSeries]] = None,
) -> OutputSeries:
    if computed_cache is not None and indicator_id in computed_cache:
        return computed_cache[indicator_id]

    cls = indicator_classes.get(indicator_id)
    if cls is None:
        raise ValueError(f"Indicator is unavailable: {indicator_id}")

    instance = cls()
    instance.parameters = _get_indicator_parameters(config, indicator_id, cls)
    required_ids = getattr(cls, "required_indicator_ids", None) or []

    if required_ids:
        indicator_series: IndicatorSeriesInput = {}
        for dependency_id in required_ids:
            dependency_cls = indicator_classes.get(dependency_id)
            if dependency_cls is None:
                logger.warning("Regime dependency missing: %s", dependency_id)
                continue
            try:
                dependency_series = _compute_indicator_series(
                    indicator_classes,
                    config,
                    dependency_id,
                    candles,
                    timeframe,
                    computed_cache=computed_cache,
                )
                if dependency_series:
                    indicator_series[dependency_id] = dependency_series
            except Exception as exc:
                logger.warning("Regime dependency %s failed: %s", dependency_id, exc)
        series, _ = instance.compute([], timeframe, indicator_series=indicator_series)
    else:
        series, _ = instance.compute(candles, timeframe)

    if computed_cache is not None:
        computed_cache[indicator_id] = series
    return series


def _align_series_to_candles(
    candles: List[Dict[str, Any]],
    series_points: List[Tuple[int, float]],
) -> List[Optional[float]]:
    ordered_points: List[Tuple[int, float]] = []
    for timestamp, value in series_points:
        try:
            numeric = float(value)
        except Exception:
            continue
        if math.isfinite(numeric):
            ordered_points.append((int(timestamp), numeric))
    ordered_points.sort(key=lambda item: item[0])

    aligned: List[Optional[float]] = []
    point_index = 0
    last_value: Optional[float] = None
    for candle in candles:
        candle_time = int(candle["open_time"])
        while point_index < len(ordered_points) and ordered_points[point_index][0] <= candle_time:
            last_value = ordered_points[point_index][1]
            point_index += 1
        aligned.append(last_value)
    return aligned


class DownloadManager:
    def __init__(self, db: Database):
        self._db = db
        self._lock = threading.RLock()
        self._messages: deque[str] = deque(maxlen=20)
        self._service: Optional[CandleIngestionService] = None
        self._symbol: Optional[str] = None
        self._running = False

    def _capture(self, message: str) -> None:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        with self._lock:
            self._messages.appendleft(f"{stamp} UTC  {message}")

    def start(self, symbol: str) -> None:
        symbol = _safe_symbol(symbol)
        with self._lock:
            if self._running and self._symbol == symbol:
                return
            if self._service is not None:
                self._service.stop()
            self._symbol = symbol
            self._messages.clear()
            self._service = CandleIngestionService(
                self._db,
                symbol,
                poll_interval_sec=POLL_INTERVAL_SEC,
                on_progress=self._capture,
                start_date="",
            )
            self._service.start()
            self._running = True
            self._capture(f"Live download started for {symbol}")

    def stop(self) -> None:
        with self._lock:
            if self._service is not None:
                self._service.stop()
            self._service = None
            self._running = False

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "symbol": self._symbol,
                "messages": list(self._messages),
            }


class MarketRuntime:
    def __init__(self, db_path: Path, live: bool):
        self.db_path = db_path
        self.db = Database(str(db_path))
        self.config = _base_config()
        self.indicator_classes, self.indicator_errors = _discover_indicator_classes()
        self.downloads = DownloadManager(self.db)
        self._cache_lock = threading.RLock()
        self._cache: Dict[Tuple[str, str, Optional[int]], Dict[str, Any]] = {}
        if live:
            self.downloads.start(DEFAULT_SYMBOL)

    def close(self) -> None:
        self.downloads.stop()

    def symbols(self) -> List[str]:
        symbols: set[str] = set()
        with self.db._lock:
            with self.db._conn() as conn:
                for timeframe in CANDLE_TABLES:
                    table = f"candles_{timeframe}"
                    try:
                        rows = conn.execute(f"SELECT DISTINCT symbol FROM {table} ORDER BY symbol").fetchall()
                    except Exception:
                        rows = []
                    for (symbol,) in rows:
                        if symbol:
                            symbols.add(str(symbol).upper())
        return sorted(symbols) or [DEFAULT_SYMBOL]

    def bounds(self, symbol: str, timeframe: str) -> Dict[str, Any]:
        symbol = _safe_symbol(symbol)
        timeframe = _safe_timeframe(timeframe)
        table = f"candles_{timeframe}"
        with self.db._lock:
            with self.db._conn() as conn:
                row = conn.execute(
                    f"SELECT COUNT(*), MIN(open_time), MAX(open_time) FROM {table} WHERE symbol = ?",
                    (symbol,),
                ).fetchone()
        count = int(row[0] or 0) if row else 0
        first_ms = int(row[1]) if row and row[1] is not None else None
        last_ms = int(row[2]) if row and row[2] is not None else None
        return {
            "count": count,
            "firstOpenTime": first_ms,
            "firstOpenTimeUtc": _utc_iso(first_ms),
            "lastOpenTime": last_ms,
            "lastOpenTimeUtc": _utc_iso(last_ms),
        }

    def state(self) -> Dict[str, Any]:
        symbols = self.symbols()
        latest = {
            timeframe: self.bounds(DEFAULT_SYMBOL, timeframe)
            for timeframe in CANDLE_TABLES
        }
        return {
            "symbols": symbols,
            "timeframes": list(CANDLE_TABLES),
            "defaultSymbol": DEFAULT_SYMBOL if DEFAULT_SYMBOL in symbols else symbols[0],
            "defaultTimeframe": DEFAULT_TIMEFRAME,
            "defaultLimit": DEFAULT_LIMIT,
            "maxVisibleCandles": MAX_VISIBLE_CANDLES,
            "percentileWindowDays": PERCENTILE_WINDOW_DAYS,
            "dbPath": str(self.db_path),
            "indicatorErrors": self.indicator_errors,
            "latest": latest,
            "live": self.downloads.status(),
        }

    def start_live(self, symbol: str) -> Dict[str, Any]:
        self.downloads.start(symbol)
        return self.downloads.status()

    def _load_full_dataset(self, symbol: str, timeframe: str) -> List[Dict[str, Any]]:
        table = f"candles_{timeframe}"
        with self.db._lock:
            with self.db._conn() as conn:
                conn.row_factory = None
                rows = conn.execute(
                    f"""
                    SELECT open_time, open, high, low, close, volume
                    FROM {table}
                    WHERE symbol = ?
                    ORDER BY open_time
                    """,
                    (symbol,),
                ).fetchall()

        return [
            {
                "open_time": int(row[0]),
                "open": _finite_float(row[1]),
                "high": _finite_float(row[2]),
                "low": _finite_float(row[3]),
                "close": _finite_float(row[4]),
                "volume": _finite_float(row[5]),
            }
            for row in rows
        ]

    def _bounds_from_candles(self, candles: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not candles:
            return {
                "count": 0,
                "firstOpenTime": None,
                "firstOpenTimeUtc": None,
                "lastOpenTime": None,
                "lastOpenTimeUtc": None,
            }
        first_ms = int(candles[0]["open_time"])
        last_ms = int(candles[-1]["open_time"])
        return {
            "count": len(candles),
            "firstOpenTime": first_ms,
            "firstOpenTimeUtc": _utc_iso(first_ms),
            "lastOpenTime": last_ms,
            "lastOpenTimeUtc": _utc_iso(last_ms),
        }

    def _full_market_data(self, symbol: str, timeframe: str) -> Dict[str, Any]:
        candles = self._load_full_dataset(symbol, timeframe)
        bounds = self._bounds_from_candles(candles)

        regime_values: List[Optional[float]]
        if REGIME_INDICATOR_ID not in self.indicator_classes or not candles:
            regime_values = [None for _ in candles]
        else:
            computed: Dict[str, OutputSeries] = {}
            regime_series = _compute_indicator_series(
                self.indicator_classes,
                self.config,
                REGIME_INDICATOR_ID,
                candles,
                timeframe,
                computed_cache=computed,
            )
            regime_values = _align_series_to_candles(candles, regime_series.get("regime") or [])

        top_tertile, p90, zones = _rolling_regime_thresholds(candles, regime_values)

        enriched = []
        for candle, regime, tertile_value, p90_value, zone in zip(candles, regime_values, top_tertile, p90, zones):
            item = dict(candle)
            item["time_utc"] = _utc_iso(int(candle["open_time"]))
            item["regime"] = regime
            item["regime_top_tertile"] = tertile_value
            item["regime_p90"] = p90_value
            item["regime_zone"] = zone
            enriched.append(item)

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": enriched,
            "bounds": bounds,
            "calculation": {
                "source": "full_dataset",
                "percentileWindowDays": PERCENTILE_WINDOW_DAYS,
                "calculatedCandles": len(enriched),
            },
        }

    def market_data(self, symbol: str, timeframe: str, visible_limit: Optional[int]) -> Dict[str, Any]:
        symbol = _safe_symbol(symbol)
        timeframe = _safe_timeframe(timeframe)

        bounds = self.bounds(symbol, timeframe)
        last_ms = bounds["lastOpenTime"]
        cache_key = (symbol, timeframe, last_ms)
        with self._cache_lock:
            cached = self._cache.get(cache_key)

        if last_ms is None:
            payload = {
                "symbol": symbol,
                "timeframe": timeframe,
                "candles": [],
                "bounds": bounds,
                "calculation": {
                    "source": "full_dataset",
                    "percentileWindowDays": PERCENTILE_WINDOW_DAYS,
                    "calculatedCandles": 0,
                },
                "live": self.downloads.status(),
            }
            return payload

        if cached is None:
            cached = self._full_market_data(symbol, timeframe)
            actual_key = (symbol, timeframe, cached["bounds"]["lastOpenTime"])
            with self._cache_lock:
                self._cache.clear()
                self._cache[actual_key] = cached

        full_candles = cached["candles"]
        visible = full_candles if visible_limit is None else full_candles[-visible_limit:]
        payload = {
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": visible,
            "bounds": cached["bounds"],
            "display": {
                "mode": "all" if visible_limit is None else "last",
                "requestedLimit": None if visible_limit is None else visible_limit,
                "visibleCandles": len(visible),
            },
            "calculation": cached["calculation"],
            "live": self.downloads.status(),
        }
        return payload


def _read_json_body(handler: BaseHTTPRequestHandler) -> Dict[str, Any]:
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        length = 0
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def make_handler(runtime: MarketRuntime) -> Type[BaseHTTPRequestHandler]:
    class LocalHandler(BaseHTTPRequestHandler):
        server_version = "MarketMetricsLocal/1.0"

        def _json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _file(self, path: Path) -> None:
            if not path.exists() or not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", MIME_TYPES.get(path.suffix, "application/octet-stream"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                if path == "/api/state":
                    self._json(runtime.state())
                    return
                if path == "/api/status":
                    self._json({"live": runtime.downloads.status()})
                    return
                if path == "/api/data":
                    symbol = query.get("symbol", [DEFAULT_SYMBOL])[0]
                    timeframe = query.get("timeframe", [DEFAULT_TIMEFRAME])[0]
                    limit = query.get("limit", [DEFAULT_LIMIT])[0]
                    self._json(runtime.market_data(symbol, timeframe, _safe_limit(limit)))
                    return
                if path == "/" or path == "/index.html":
                    self._file(ROOT / "web" / "index.html")
                    return
                if path.startswith("/web/"):
                    rel = Path(path.removeprefix("/web/"))
                    target = (ROOT / "web" / rel).resolve()
                    if ROOT / "web" not in target.parents and target != ROOT / "web":
                        self.send_error(HTTPStatus.FORBIDDEN)
                        return
                    self._file(target)
                    return
                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                logger.exception("Request failed: %s", self.path)
                self._json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/live":
                    data = _read_json_body(self)
                    symbol = _safe_symbol(str(data.get("symbol") or DEFAULT_SYMBOL))
                    self._json({"live": runtime.start_live(symbol)})
                    return
                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                logger.exception("Request failed: %s", self.path)
                self._json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def log_message(self, fmt: str, *args: Any) -> None:
            logger.info("%s - %s", self.address_string(), fmt % args)

    return LocalHandler


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _pick_port(host: str, requested: int) -> int:
    for port in range(requested, requested + 25):
        if _port_available(host, port):
            return port
    raise RuntimeError(f"No free localhost port found from {requested} to {requested + 24}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the localhost MarketMetrics dashboard.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default=str(ROOT / "marketmetrics.db"))
    parser.add_argument("--no-live", action="store_true", help="Disable background candle download.")
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args()
    host = args.host
    port = _pick_port(host, args.port)
    db_path = Path(args.db).expanduser().resolve()
    runtime = MarketRuntime(db_path, live=not args.no_live)
    handler = make_handler(runtime)
    httpd = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}"
    print(f"MarketMetrics localhost dashboard: {url}")
    print(f"Database: {db_path}")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        runtime.close()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
