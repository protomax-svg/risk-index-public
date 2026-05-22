"""
UI panel for Regime Index separation confidence diagnostics.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg
from pyqtgraph.graphicsItems.DateAxisItem import DateAxisItem

from app.regime_separation import (
    DEFAULT_DIAGNOSTIC_WINDOW_DAYS,
    DEFAULT_FUTURE_HORIZON,
    FUTURE_HORIZON_OPTIONS,
    LocalSeparationSummary,
    WINDOW_DAYS,
    SeparationReport,
    SeparationSummary,
)
from app.regime_weights import BALANCED_REGIME_INDICATOR_ID, REGIME_INDICATOR_ID
from app.ui.theme import ACCENT, ACCENT_SOFT, BG_PANEL, BORDER, MUTED, TEXT


_INDEX_LABELS = {
    REGIME_INDICATOR_ID: "Stress Index Confidence",
    BALANCED_REGIME_INDICATOR_ID: "Balanced Index Confidence",
}

_CONFIDENCE_COLORS = {
    "Strong": "#34d399",
    "Medium": "#f59e0b",
    "Weak": "#f87171",
}


def _format_pct(value: Optional[float], decimals: int = 2) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100.0:.{decimals}f}%"


def _format_freq(value: float) -> str:
    return f"{value * 100.0:.1f}%"


def _apply_plot_style(plot: pg.PlotItem) -> None:
    plot.getViewBox().setBackgroundColor(BG_PANEL)
    plot.showGrid(x=True, y=True, alpha=0.18)
    plot.setMenuEnabled(False)
    plot.hideButtons()
    for axis_name in ("left", "bottom"):
        axis = plot.getAxis(axis_name)
        axis.setPen(pg.mkPen(TEXT, width=1))
        axis.setTextPen(TEXT)


class RegimeSeparationMonitor(QWidget):
    horizon_changed = Signal(int)

    def __init__(self, config: Dict[str, object], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._reports: Dict[str, SeparationReport] = {}
        self._timeframes: Dict[str, str] = {}
        self._summary_labels: Dict[str, Dict[int, Dict[str, QLabel]]] = {}
        self._local_labels: Dict[str, Dict[int, Dict[str, QLabel]]] = {}
        self._threshold_labels: Dict[str, Dict[str, QLabel]] = {}
        self._updating_horizon = False

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        card = QFrame(self)
        card.setObjectName("ChartCard")
        root.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(10)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Index Confidence / Regime Separation", self)
        title.setObjectName("ChartTitle")
        self._meta_label = QLabel("Waiting for regime separation data.", self)
        self._meta_label.setObjectName("ChartMeta")
        title_box.addWidget(title)
        title_box.addWidget(self._meta_label)
        header.addLayout(title_box, 1)

        horizon_label = QLabel("Horizon", self)
        horizon_label.setStyleSheet(f"color: {MUTED};")
        header.addWidget(horizon_label)

        self._horizon_combo = QComboBox(self)
        for option in FUTURE_HORIZON_OPTIONS:
            self._horizon_combo.addItem(f"{option} candles", option)
        configured_horizon = int(config.get("separation_future_horizon", DEFAULT_FUTURE_HORIZON))
        horizon_index = max(0, list(FUTURE_HORIZON_OPTIONS).index(configured_horizon)) if configured_horizon in FUTURE_HORIZON_OPTIONS else 2
        self._horizon_combo.setCurrentIndex(horizon_index)
        self._horizon_combo.currentIndexChanged.connect(self._on_horizon_changed)
        header.addWidget(self._horizon_combo)
        layout.addLayout(header)

        tables = QHBoxLayout()
        tables.setSpacing(14)
        for indicator_id in (REGIME_INDICATOR_ID, BALANCED_REGIME_INDICATOR_ID):
            tables.addWidget(self._build_index_table(indicator_id), 1)
        layout.addLayout(tables)

        chart_header = QHBoxLayout()
        chart_header.setSpacing(8)
        chart_title = QLabel("Separation Trend", self)
        chart_title.setObjectName("ChartMeta")
        chart_header.addWidget(chart_title)
        chart_header.addStretch(1)

        index_label = QLabel("Index", self)
        index_label.setStyleSheet(f"color: {MUTED};")
        chart_header.addWidget(index_label)
        self._chart_index_combo = QComboBox(self)
        self._chart_index_combo.addItem("Stress", REGIME_INDICATOR_ID)
        self._chart_index_combo.addItem("Balanced", BALANCED_REGIME_INDICATOR_ID)
        self._chart_index_combo.currentIndexChanged.connect(self._refresh_chart)
        chart_header.addWidget(self._chart_index_combo)

        window_label = QLabel("Window", self)
        window_label.setStyleSheet(f"color: {MUTED};")
        chart_header.addWidget(window_label)
        self._chart_window_combo = QComboBox(self)
        for days in WINDOW_DAYS:
            self._chart_window_combo.addItem(f"{days}d", days)
        self._chart_window_combo.currentIndexChanged.connect(self._refresh_chart)
        chart_header.addWidget(self._chart_window_combo)
        layout.addLayout(chart_header)

        legend = QHBoxLayout()
        legend.setSpacing(10)
        for text, color in (
            ("RV Spread", ACCENT),
            ("DD Spread", "#f87171"),
            ("High Freq", ACCENT_SOFT),
        ):
            item = QLabel(text, self)
            item.setStyleSheet(f"color: {color}; font-weight: 600;")
            legend.addWidget(item)
        legend.addStretch(1)
        layout.addLayout(legend)

        date_axis = DateAxisItem(orientation="bottom")
        self._plot = pg.PlotItem(background=BG_PANEL, axisItems={"bottom": date_axis})
        _apply_plot_style(self._plot)
        self._plot_widget = pg.PlotWidget(plotItem=self._plot, parent=self)
        self._plot_widget.setBackground(BG_PANEL)
        self._plot_widget.setMinimumHeight(120)
        layout.addWidget(self._plot_widget, 1)

        self.sync_config(config)
        self.setMinimumHeight(300)

    def _build_index_table(self, indicator_id: str) -> QWidget:
        table = QWidget(self)
        outer = QVBoxLayout(table)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        title = QLabel(_INDEX_LABELS[indicator_id], self)
        title.setObjectName("ChartMeta")
        title.setStyleSheet(f"color: {TEXT}; font-weight: 700;")
        outer.addWidget(title)

        state_grid = QGridLayout()
        state_grid.setHorizontalSpacing(8)
        state_grid.setVerticalSpacing(3)
        self._threshold_labels[indicator_id] = {}
        for column, (key, caption) in enumerate(
            (
                ("mode", "Mode"),
                ("low", "Low"),
                ("high", "High"),
                ("confidence", "Confidence"),
            )
        ):
            caption_label = QLabel(caption, self)
            caption_label.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
            value_label = QLabel("n/a", self)
            value_label.setStyleSheet(f"color: {TEXT}; font-weight: 600;")
            state_grid.addWidget(caption_label, 0, column)
            state_grid.addWidget(value_label, 1, column)
            self._threshold_labels[indicator_id][key] = value_label
        outer.addLayout(state_grid)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        headers = ["Win", "Conf", "Abs RV", "Abs DD", "High", "Low", "N H/L"]
        for column, header in enumerate(headers):
            label = QLabel(header, self)
            label.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
            grid.addWidget(label, 0, column)

        self._summary_labels[indicator_id] = {}
        for row, days in enumerate(WINDOW_DAYS, start=1):
            self._summary_labels[indicator_id][days] = {}
            window_label = QLabel(f"{days}d", self)
            grid.addWidget(window_label, row, 0)
            for column, key in enumerate(("confidence", "rv", "dd", "high", "low", "n"), start=1):
                label = QLabel("n/a", self)
                label.setMinimumWidth(46)
                if key == "confidence":
                    label.setMinimumWidth(58)
                    label.setStyleSheet("font-weight: 700;")
                grid.addWidget(label, row, column)
                self._summary_labels[indicator_id][days][key] = label
        outer.addLayout(grid)

        local_title = QLabel("Local Relative Spread", self)
        local_title.setObjectName("ChartMeta")
        local_title.setStyleSheet(f"color: {MUTED}; font-weight: 700;")
        outer.addWidget(local_title)

        local_grid = QGridLayout()
        local_grid.setHorizontalSpacing(8)
        local_grid.setVerticalSpacing(4)
        local_headers = ["Win", "Local RV", "Local DD", "Split", "N U/L"]
        for column, header in enumerate(local_headers):
            label = QLabel(header, self)
            label.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
            local_grid.addWidget(label, 0, column)

        self._local_labels[indicator_id] = {}
        for row, days in enumerate(WINDOW_DAYS, start=1):
            self._local_labels[indicator_id][days] = {}
            local_grid.addWidget(QLabel(f"{days}d", self), row, 0)
            for column, key in enumerate(("rv", "dd", "split", "n"), start=1):
                label = QLabel("n/a", self)
                label.setMinimumWidth(50)
                local_grid.addWidget(label, row, column)
                self._local_labels[indicator_id][days][key] = label
        outer.addLayout(local_grid)
        return table

    def _on_horizon_changed(self, *_args: object) -> None:
        if self._updating_horizon:
            return
        self.horizon_changed.emit(self.get_horizon())

    def get_horizon(self) -> int:
        value = self._horizon_combo.currentData()
        return int(value) if value is not None else DEFAULT_FUTURE_HORIZON

    def set_report(self, indicator_id: str, timeframe: str, report: SeparationReport) -> None:
        self._reports[indicator_id] = report
        self._timeframes[indicator_id] = timeframe
        self._update_threshold_state(indicator_id, report)
        self._update_table(indicator_id, report)
        self._update_meta()
        self._refresh_chart()

    def clear_report(self, indicator_id: str, message: str = "n/a") -> None:
        self._reports.pop(indicator_id, None)
        self._timeframes.pop(indicator_id, None)
        for label in self._threshold_labels.get(indicator_id, {}).values():
            label.setText(message)
            label.setStyleSheet("")
        for labels_by_day in self._summary_labels.get(indicator_id, {}).values():
            for label in labels_by_day.values():
                label.setText(message)
                label.setStyleSheet("")
        for labels_by_day in self._local_labels.get(indicator_id, {}).values():
            for label in labels_by_day.values():
                label.setText(message)
                label.setStyleSheet("")
        self._update_meta()
        self._refresh_chart()

    def sync_config(self, config: Dict[str, object]) -> None:
        horizon = int(config.get("separation_future_horizon", DEFAULT_FUTURE_HORIZON))
        self._updating_horizon = True
        try:
            for index in range(self._horizon_combo.count()):
                if int(self._horizon_combo.itemData(index)) == horizon:
                    self._horizon_combo.setCurrentIndex(index)
                    break
        finally:
            self._updating_horizon = False

        diagnostic_window = int(config.get("adaptive_threshold_window_days", DEFAULT_DIAGNOSTIC_WINDOW_DAYS))
        for index in range(self._chart_window_combo.count()):
            if int(self._chart_window_combo.itemData(index)) == diagnostic_window:
                self._chart_window_combo.setCurrentIndex(index)
                break
        self._update_meta()

    def _update_threshold_state(self, indicator_id: str, report: SeparationReport) -> None:
        labels = self._threshold_labels.get(indicator_id)
        if not labels:
            return
        decision = report.threshold_decision
        if decision is None:
            labels["mode"].setText("Manual")
            labels["low"].setText("n/a")
            labels["high"].setText("n/a")
            labels["confidence"].setText("n/a")
            return

        confidence = decision.confidence
        if confidence == "Manual":
            summary = report.summaries.get(decision.diagnostic_window_days)
            confidence = summary.confidence if summary is not None else "n/a"
        color = _CONFIDENCE_COLORS.get(confidence, TEXT)
        labels["mode"].setText(decision.mode)
        labels["low"].setText(_format_pct(decision.low_threshold, decimals=1))
        labels["high"].setText(_format_pct(decision.high_threshold, decimals=1))
        labels["confidence"].setText(confidence)
        labels["confidence"].setStyleSheet(f"color: {color}; font-weight: 700;")

    def _update_table(self, indicator_id: str, report: SeparationReport) -> None:
        for days in WINDOW_DAYS:
            summary = report.summaries.get(days)
            if summary is None:
                continue
            self._set_summary_row(indicator_id, days, summary)
            local_summary = report.local_summaries.get(days)
            if local_summary is not None:
                self._set_local_row(indicator_id, days, local_summary)

    def _set_summary_row(self, indicator_id: str, days: int, summary: SeparationSummary) -> None:
        labels = self._summary_labels[indicator_id][days]
        confidence_color = _CONFIDENCE_COLORS.get(summary.confidence, TEXT)
        labels["confidence"].setText(summary.confidence)
        labels["confidence"].setStyleSheet(f"color: {confidence_color}; font-weight: 700;")
        labels["rv"].setText(_format_pct(summary.rv_spread))
        labels["dd"].setText(_format_pct(summary.dd_spread))
        labels["high"].setText(_format_freq(summary.high_freq))
        labels["low"].setText(_format_freq(summary.low_freq))
        labels["n"].setText(f"{summary.n_high}/{summary.n_low}")
        for key in ("rv", "dd", "high", "low", "n"):
            labels[key].setStyleSheet(f"color: {TEXT if summary.reliable else MUTED};")

    def _set_local_row(self, indicator_id: str, days: int, summary: LocalSeparationSummary) -> None:
        labels = self._local_labels[indicator_id][days]
        labels["rv"].setText(_format_pct(summary.rv_spread))
        labels["dd"].setText(_format_pct(summary.dd_spread))
        labels["split"].setText(summary.split_type.title())
        labels["n"].setText(f"{summary.n_upper}/{summary.n_lower}")
        for key in ("rv", "dd", "split", "n"):
            labels[key].setStyleSheet(f"color: {TEXT if summary.reliable else MUTED};")

    def _update_meta(self) -> None:
        if not self._reports:
            self._meta_label.setText("Waiting for regime separation data.")
            return
        parts = [f"Horizon {self.get_horizon()} candles"]
        latest_times = [
            report.latest_sample_time_ms
            for report in self._reports.values()
            if report.latest_sample_time_ms is not None
        ]
        if latest_times:
            latest = max(int(value) for value in latest_times)
            label = datetime.fromtimestamp(latest / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            parts.append(f"latest fully-known sample {label}")
        if self._timeframes:
            parts.append("TF " + "/".join(sorted(set(self._timeframes.values()))))
        self._meta_label.setText(" | ".join(parts))

    def _refresh_chart(self, *_args: object) -> None:
        self._plot.clear()
        indicator_id = self._chart_index_combo.currentData()
        days = self._chart_window_combo.currentData()
        if indicator_id is None or days is None:
            return
        report = self._reports.get(str(indicator_id))
        if report is None:
            return
        points = report.chart_series.get(int(days), [])
        if not points:
            return

        rv_x = [point.timestamp_ms / 1000.0 for point in points if point.rv_spread is not None]
        rv_y = [point.rv_spread * 100.0 for point in points if point.rv_spread is not None]
        dd_x = [point.timestamp_ms / 1000.0 for point in points if point.dd_spread is not None]
        dd_y = [point.dd_spread * 100.0 for point in points if point.dd_spread is not None]
        freq_x = [point.timestamp_ms / 1000.0 for point in points]
        freq_y = [point.high_freq * 100.0 for point in points]

        if rv_x:
            self._plot.plot(rv_x, rv_y, pen=pg.mkPen(ACCENT, width=2))
        if dd_x:
            self._plot.plot(dd_x, dd_y, pen=pg.mkPen("#f87171", width=2))
        if freq_x:
            self._plot.plot(freq_x, freq_y, pen=pg.mkPen(ACCENT_SOFT, width=2))

        self._plot.setLabel("left", "Percent", color=TEXT)
        self._plot.getViewBox().enableAutoRange()
