"""
Dialog for editing Regime Index and Balanced Regime Index weights.
"""

from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.regime_weights import (
    BALANCED_REGIME_INDICATOR_ID,
    REGIME_INDICATOR_ID,
    WEIGHT_PRESET_ORDER,
    get_indicator_weight_config,
    get_indicator_weight_presets,
    get_indicator_weight_spec,
    normalize_indicator_weight_config,
    set_indicator_weight_config,
)
from app.ui.theme import STYLESHEET


class _WeightEditor(QWidget):
    def __init__(self, indicator_id: str, initial_config: Dict[str, Any], parent=None):
        super().__init__(parent)
        self._indicator_id = indicator_id
        self._spec = get_indicator_weight_spec(indicator_id)
        self._presets = get_indicator_weight_presets(indicator_id)
        self._updating = False
        self._block_spins: Dict[str, QDoubleSpinBox] = {}
        self._component_spins: Dict[str, Dict[str, QDoubleSpinBox]] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        intro = QLabel(
            "Weights are normalized at both levels. Setting a component or block weight to 0 disables it."
        )
        intro.setObjectName("DialogHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        header = QHBoxLayout()
        header.setSpacing(8)

        preset_label = QLabel("Preset")
        header.addWidget(preset_label)

        self._preset_combo = QComboBox(self)
        self._preset_combo.addItems(WEIGHT_PRESET_ORDER)
        self._preset_combo.currentTextChanged.connect(self._on_preset_changed)
        header.addWidget(self._preset_combo)

        self._reset_button = QPushButton("Reset to Default", self)
        self._reset_button.clicked.connect(self._reset_to_default)
        header.addWidget(self._reset_button)
        header.addStretch(1)
        layout.addLayout(header)

        block_group = QGroupBox("Block Weights", self)
        block_form = QFormLayout(block_group)
        for block_id, block_label in self._spec["blocks"]:
            spin = self._make_spin()
            self._block_spins[block_id] = spin
            block_form.addRow(block_label, spin)
        layout.addWidget(block_group)

        for block_id, block_label in self._spec["blocks"]:
            component_group = QGroupBox(f"{block_label} Components", self)
            component_form = QFormLayout(component_group)
            self._component_spins[block_id] = {}
            for component_id, component_label in self._spec["components"][block_id]:
                spin = self._make_spin()
                self._component_spins[block_id][component_id] = spin
                component_form.addRow(component_label, spin)
            layout.addWidget(component_group)

        layout.addStretch(1)
        self._apply_weight_config(initial_config)

    def _make_spin(self) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(self)
        spin.setRange(0.0, 10.0)
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.valueChanged.connect(self._on_manual_edit)
        return spin

    def _apply_weight_config(self, weight_config: Dict[str, Any]) -> None:
        normalized = normalize_indicator_weight_config(self._indicator_id, weight_config)
        self._updating = True
        try:
            self._preset_combo.setCurrentText(normalized.get("preset", "Default"))
            for block_id, spin in self._block_spins.items():
                spin.setValue(float(normalized["blocks"][block_id]))
            for block_id, spins in self._component_spins.items():
                for component_id, spin in spins.items():
                    spin.setValue(float(normalized["components"][block_id][component_id]))
        finally:
            self._updating = False

    def _on_preset_changed(self, preset_name: str) -> None:
        if self._updating or preset_name == "Custom":
            return
        preset = self._presets.get(preset_name)
        if preset is not None:
            self._apply_weight_config(preset)

    def _on_manual_edit(self, _value: float) -> None:
        if self._updating:
            return
        if self._preset_combo.currentText() == "Custom":
            return
        self._updating = True
        try:
            self._preset_combo.setCurrentText("Custom")
        finally:
            self._updating = False

    def _reset_to_default(self) -> None:
        self._apply_weight_config(self._presets["Default"])

    def get_weight_config(self) -> Dict[str, Any]:
        config = {
            "preset": self._preset_combo.currentText(),
            "blocks": {block_id: spin.value() for block_id, spin in self._block_spins.items()},
            "components": {
                block_id: {component_id: spin.value() for component_id, spin in spins.items()}
                for block_id, spins in self._component_spins.items()
            },
        }
        return normalize_indicator_weight_config(self._indicator_id, config)


class RegimeWeightsDialog(QDialog):
    def __init__(self, config: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Regime Weights")
        self.setStyleSheet(STYLESHEET)
        self.setMinimumSize(760, 700)
        self._config = dict(config)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Tune block weights and component weights for both regime composites. "
            "The final index remains normalized and clamped to the [0, 1] range."
        )
        intro.setObjectName("DialogHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        tabs = QTabWidget(self)
        self._regime_editor = _WeightEditor(
            REGIME_INDICATOR_ID,
            get_indicator_weight_config(self._config, REGIME_INDICATOR_ID),
            self,
        )
        self._balanced_editor = _WeightEditor(
            BALANCED_REGIME_INDICATOR_ID,
            get_indicator_weight_config(self._config, BALANCED_REGIME_INDICATOR_ID),
            self,
        )
        tabs.addTab(self._wrap_editor(self._regime_editor), "Regime Index")
        tabs.addTab(self._wrap_editor(self._balanced_editor), "Balanced Regime")
        layout.addWidget(tabs, stretch=1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _wrap_editor(self, editor: QWidget) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(editor)
        return scroll

    def get_config(self) -> Dict[str, Any]:
        out = dict(self._config)
        set_indicator_weight_config(out, REGIME_INDICATOR_ID, self._regime_editor.get_weight_config())
        set_indicator_weight_config(out, BALANCED_REGIME_INDICATOR_ID, self._balanced_editor.get_weight_config())
        return out
