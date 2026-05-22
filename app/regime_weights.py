"""Fixed default weights for the localhost Regime Index."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict

REGIME_INDICATOR_ID = "regime_index"

REGIME_WEIGHT_CONFIG_KEY = "regime_weight_config"

WEIGHT_PRESET_ORDER = ["Default"]

WeightConfig = Dict[str, Any]

REGIME_WEIGHT_SPEC: WeightConfig = {
    "title": "Regime Index",
    "blocks": [
        ("stress", "Stress"),
        ("downside", "Downside"),
        ("structure", "Structure"),
    ],
    "components": {
        "stress": [
            ("vov", "Vol of Vol"),
            ("kurt", "Realized Kurtosis"),
            ("amihud", "Amihud Illiquidity"),
            ("ui", "Ulcer Index"),
            ("vr", "Volatility Regime Ratio"),
        ],
        "downside": [
            ("asym", "Down/Up Vol Asymmetry"),
            ("mdd", "Max Drawdown Pain"),
            ("down_dev", "Downside Deviation"),
            ("es", "Expected Shortfall"),
            ("neg_skew", "Negative Skew"),
        ],
        "structure": [
            ("one_pe", "One Minus Permutation Entropy"),
            ("hurst", "Hurst Exponent"),
            ("abs_acf", "Absolute Returns Autocorr"),
            ("vretcorr", "Volume / Absolute Return Corr"),
        ],
    },
}

DEFAULT_WEIGHT_CONFIGS: Dict[str, WeightConfig] = {
    REGIME_INDICATOR_ID: {
        "preset": "Default",
        "blocks": {"stress": 0.7, "downside": 0.0, "structure": 0.3},
        "components": {
            "stress": {"vov": 1.0, "kurt": 1.0, "amihud": 1.0, "ui": 1.0, "vr": 1.0},
            "downside": {"asym": 1.0, "mdd": 1.0, "down_dev": 1.0, "es": 1.0, "neg_skew": 1.0},
            "structure": {"one_pe": 1.0, "hurst": 1.0, "abs_acf": 1.0, "vretcorr": 1.0},
        },
    },
}

_WEIGHT_SPECS = {
    REGIME_INDICATOR_ID: REGIME_WEIGHT_SPEC,
}

_CONFIG_KEYS = {
    REGIME_INDICATOR_ID: REGIME_WEIGHT_CONFIG_KEY,
}


def is_weight_controlled_indicator(indicator_id: str) -> bool:
    return indicator_id in DEFAULT_WEIGHT_CONFIGS


def get_indicator_weight_spec(indicator_id: str) -> WeightConfig:
    return deepcopy(_WEIGHT_SPECS[indicator_id])


def get_indicator_weight_presets(indicator_id: str) -> Dict[str, WeightConfig]:
    return {"Default": get_default_indicator_weight_config(indicator_id)}


def get_indicator_weight_config_key(indicator_id: str) -> str:
    return _CONFIG_KEYS[indicator_id]


def get_default_indicator_weight_config(indicator_id: str) -> WeightConfig:
    return deepcopy(DEFAULT_WEIGHT_CONFIGS[indicator_id])


def normalize_indicator_weight_config(indicator_id: str, raw_config: Any = None) -> WeightConfig:
    return get_default_indicator_weight_config(indicator_id)


def get_indicator_weight_config(app_config: Dict[str, Any], indicator_id: str) -> WeightConfig:
    return get_default_indicator_weight_config(indicator_id)


def set_indicator_weight_config(app_config: Dict[str, Any], indicator_id: str, weight_config: WeightConfig) -> None:
    app_config[get_indicator_weight_config_key(indicator_id)] = get_default_indicator_weight_config(indicator_id)
