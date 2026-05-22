"""
Application configuration: load/save from JSON file.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.regime_weights import (
    REGIME_INDICATOR_ID,
    get_default_indicator_weight_config,
)

DEFAULT_STORAGE_PATH = os.path.join(os.path.expanduser("~"), ".marketmetrics")
DEFAULT_DB_PATH = os.path.join(DEFAULT_STORAGE_PATH, "marketmetrics.db")
DEFAULT_CONFIG_PATH = os.path.join(DEFAULT_STORAGE_PATH, "config.json")

DEFAULTS = {
    "symbol": "BTCUSDT",
    "storage_path": DEFAULT_STORAGE_PATH,
    "retention_mode": "days",  # "days" | "size_gb"
    "retention_days": 90,
    "retention_size_gb": 5.0,
    "ngrok_liquidations_url": "",
    "liquidations_reconnect_delay_sec": 5,
    "candle_poll_interval_sec": 60,
    "candle_start_date": "",  # YYYY-MM-DD: download candles from this date to now (empty = app-selected auto history window)
    "date_range_days": 90,
    "regime_highlight_low": 0.35,
    "regime_highlight_high": 0.65,
    "adaptive_thresholds_enabled": False,
    "adaptive_threshold_window_days": 30,
    "separation_future_horizon": 24,
    "regime_weight_config": get_default_indicator_weight_config(REGIME_INDICATOR_ID),
}


def _merge_defaults(default_value: Any, user_value: Any) -> Any:
    if isinstance(default_value, dict) and isinstance(user_value, dict):
        merged = deepcopy(default_value)
        for key, value in user_value.items():
            if key in merged:
                merged[key] = _merge_defaults(merged[key], value)
        return merged
    return user_value


def ensure_storage_dir(path: str) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    p = path or DEFAULT_CONFIG_PATH
    if not os.path.exists(p):
        ensure_storage_dir(os.path.dirname(p))
        return deepcopy(DEFAULTS)
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        out = deepcopy(DEFAULTS)
        for k, v in data.items():
            if k in out:
                out[k] = _merge_defaults(out[k], v)
        return out
    except Exception:
        return deepcopy(DEFAULTS)


def save_config(config: Dict[str, Any], path: Optional[str] = None) -> None:
    p = path or DEFAULT_CONFIG_PATH
    ensure_storage_dir(os.path.dirname(p))
    with open(p, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)


def get_db_path(config: Dict[str, Any]) -> str:
    sp = config.get("storage_path") or DEFAULT_STORAGE_PATH
    return os.path.join(sp, "marketmetrics.db")


def get_custom_indicators_dir(config: Dict[str, Any]) -> str:
    """Return <storage_path>/custom_indicators/; ensure it exists."""
    sp = config.get("storage_path") or DEFAULT_STORAGE_PATH
    path = os.path.join(sp, "custom_indicators")
    ensure_storage_dir(path)
    return path
