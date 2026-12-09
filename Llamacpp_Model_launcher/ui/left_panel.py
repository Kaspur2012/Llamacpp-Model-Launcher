# Full updated file for clarity, though changes are minimal
# Llamacpp_Model_launcher/ui/left_panel.py

from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QComboBox, QCheckBox, QStackedWidget, QTextEdit)
from PyQt6.QtGui import QFont, QTextCursor, QTextCharFormat
from PyQt6.QtCore import pyqtSignal
from .parameter_browser import ParameterBrowser
from .summary_panel import SummaryPanel
from Llamacpp_Model_launcher.parameters_db import HELP_DOCUMENTATION


class LeftPanel(QWidget):
    """Manages the main control and display area of the application."""
    dir_browse_clicked = pyqtSignal()
    file_browse_clicked = pyqtSignal()
    model_selected = pyqtSignal(int)
    load_model_clicked = pyqtSignal()
    unload_model_clicked = pyqtSignal()
    tune_model_clicked = pyqtSignal()
    tune_model_cancelled = pyqtSignal()  # NEW signal
    exit_clicked = pyqtSignal()
    webui_toggled = pyqtSignal(bool)
    run_tuning_from_summary = pyqtSignal(dict)
    tuning_cancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._showing_commands = False
        self._showing_help = False
        self._showing_summary = False
        self._is_tuning = False  # NEW state variable
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        path_layout = QHBoxLayout()
        self.llamacpp_dir_label = QLabel('Llama.cpp Directory: Not Set')
        self.llamacpp_dir_label.setWordWrap(True)
        browse_dir_button = QPushButton('Browse...')
        browse_dir_button.clicked.connect(self.dir_browse_clicked)
        self.models_file_label = QLabel('Models File: Not Set')
        self.models_file_label.setWordWrap(True)
        browse_file_button = QPushButton('Browse...')
        browse_file_button.clicked.connect(self.file_browse_clicked)
        path_layout.addWidget(self.llamacpp_dir_label, 1)
        path_layout.addWidget(browse_dir_button)
        path_layout.addWidget(self.models_file_label, 1)
        path_layout.addWidget(browse_file_button)
        layout.addLayout(path_layout)

        self.model_dropdown = QComboBox()
        self.model_dropdown.currentIndexChanged.connect(self.model_selected)
        layout.addWidget(self.model_dropdown)

        options_layout = QHBoxLayout()
        # Both default OFF. A model swap is unattended (Swap-Model.ps1 drives it), and a
        # browser tab on every load is noise; MainWindow persists whatever the user picks.
        self.webui_checkbox = QCheckBox('Enable Web UI')
        self.webui_checkbox.setChecked(False)
        # toggled(bool) instead of stateChanged: stateChanged delivers a
        # CheckState whose int value differs between Qt builds, while toggled
        # always delivers a plain bool.
        self.webui_checkbox.toggled.connect(self.webui_toggled)
        self.open_on_load_checkbox = QCheckBox('Auto-Open Web UI')
        self.open_on_load_checkbox.setChecked(False)
        options_layout.addWidget(self.webui_checkbox)
        options_layout.addWidget(self.open_on_load_checkbox)
        options_layout.addStretch()
        layout.addLayout(options_layout)

        controls_layout = QHBoxLayout()
        self.load_button = QPushButton('Load Model')
        self.unload_button = QPushButton('Unload Model')
        self.tuning_wizard_button = QPushButton("Tune Model")
        self.tuning_wizard_button.setStyleSheet("font-weight: bold;")
        self.system_button = QPushButton('System')
        self.system_button.setVisible(False)
        self.commands_button = QPushButton('Commands')
        self.help_button = QPushButton('Help')
        self.exit_button = QPushButton('Exit')

        self.load_button.clicked.connect(self.load_model_clicked)
        self.unload_button.clicked.connect(self.unload_model_clicked)
        self.tuning_wizard_button.clicked.connect(self._on_tune_button_clicked)  # MODIFIED connection
        self.exit_button.clicked.connect(self.exit_clicked)
        self.system_button.clicked.connect(self._toggle_summary_view)
        self.commands_button.clicked.connect(self._toggle_commands_view)
        self.help_button.clicked.connect(self._toggle_help_view)

        self.status_label = QLabel('Status: Unloaded')
        self.status_indicator = QLabel()

        controls_layout.addWidget(self.load_button)
        controls_layout.addWidget(self.unload_button)
        controls_layout.addStretch(1)
        controls_layout.addWidget(self.status_indicator)
        controls_layout.addWidget(self.status_label)
        controls_layout.addStretch(1)
        controls_layout.addWidget(self.tuning_wizard_button)
        controls_layout.addWidget(self.system_button)
        controls_layout.addWidget(self.commands_button)
        controls_layout.addWidget(self.help_button)
        controls_layout.addWidget(self.exit_button)
        layout.addLayout(controls_layout)

        self.view_stack = QStackedWidget()
        self.output_viewer = QTextEdit()
        self._log_chars = 0  # approximate size of the output document
        self.output_viewer.setReadOnly(True)
        self.output_viewer.setFont(QFont('Menlo', 10))
        self.parameter_browser = ParameterBrowser()
        self.help_viewer = QTextEdit()
        self.help_viewer.setReadOnly(True)
        self.summary_viewer = SummaryPanel()
        self.summary_viewer.run_tuning.connect(self.run_tuning_from_summary)
        self.summary_viewer.tuning_cancelled.connect(self.tuning_cancelled.emit)

        self.view_stack.addWidget(self.output_viewer)  # Index 0
        self.view_stack.addWidget(self.parameter_browser)  # Index 1
        self.view_stack.addWidget(self.help_viewer)  # Index 2
        self.view_stack.addWidget(self.summary_viewer)  # Index 3
        layout.addWidget(self.view_stack)

    # NEW: Method to handle the button's context-aware click
    def _on_tune_button_clicked(self):
        if self._is_tuning:
            self.tune_model_cancelled.emit()
        else:
            self.tune_model_clicked.emit()

    # NEW: Method to transform the button into a cancel button and back
    def set_tuning_mode(self, is_tuning):
        self._is_tuning = is_tuning
        if is_tuning:
            # Remember the user's preferences so they can be restored after tuning
            self._pre_tuning_webui = self.webui_checkbox.isChecked()
            self._pre_tuning_auto_open = self.open_on_load_checkbox.isChecked()
            self.webui_checkbox.setChecked(False)
            self.open_on_load_checkbox.setChecked(False)
            self.tuning_wizard_button.setText("Cancel Tuning")
            self.tuning_wizard_button.setStyleSheet("background-color: #C62828; color: white; font-weight: bold;")
            self.tuning_wizard_button.setEnabled(True)  # Cancel must always be enabled
            self.load_button.setEnabled(False)
            self.unload_button.setEnabled(False)
        else:
            self.tuning_wizard_button.setText("Tune Model")
            self.tuning_wizard_button.setStyleSheet("font-weight: bold;")
            # Restore the Web UI checkboxes to the state they had before tuning
            if hasattr(self, '_pre_tuning_webui'):
                self.webui_checkbox.setChecked(self._pre_tuning_webui)
                self.open_on_load_checkbox.setChecked(self._pre_tuning_auto_open)
            # The regular enabled state is restored by update_button_states

    def _set_view(self, index):
        self.view_stack.setCurrentIndex(index)
        self._showing_commands = (index == 1)
        self._showing_help = (index == 2)
        self._showing_summary = (index == 3)
        self.commands_button.setText("Show Output" if self._showing_commands else "Commands")
        self.help_button.setText("Show Output" if self._showing_help else "Help")
        self.system_button.setText("Show Output" if self._showing_summary else "System")

    def _toggle_summary_view(self):
        self._set_view(0 if self._showing_summary else 3)

    def show_summary_view(self):
        self.system_button.setVisible(True)
        self._set_view(3)

    def display_summary(self, data):
        self.summary_viewer.populate(data)

    def _toggle_commands_view(self):
        self._set_view(0 if self._showing_commands else 1)

    def _toggle_help_view(self):
        if self._showing_help:
            self._set_view(0)
        else:
            self._load_and_display_documentation()
            self._set_view(2)

    def _load_and_display_documentation(self):
        if self.help_viewer.toPlainText(): return
        if HELP_DOCUMENTATION:
            self.help_viewer.setMarkdown(HELP_DOCUMENTATION)
        else:
            self.help_viewer.setMarkdown("### Error\nHelp documentation could not be loaded.")

    def update_path_labels(self, dir_path, models_path, dir_valid, models_valid):
        error_style = "color: #F44336; font-weight: bold;"
        if not dir_path:
            self.llamacpp_dir_label.setText('Llama.cpp Directory: Not Set');
            self.llamacpp_dir_label.setStyleSheet("")
        elif not dir_valid:
            self.llamacpp_dir_label.setText('Llama.cpp Directory: NOT FOUND');
            self.llamacpp_dir_label.setStyleSheet(
                error_style)
        else:
            self.llamacpp_dir_label.setText(f'Llama.cpp Directory: {dir_path}');
            self.llamacpp_dir_label.setStyleSheet(
                "")
        if not models_path:
            self.models_file_label.setText('Models File: Not Set');
            self.models_file_label.setStyleSheet("")
        elif not models_valid:
            self.models_file_label.setText('Models File: NOT FOUND');
            self.models_file_label.setStyleSheet(error_style)
        else:
            self.models_file_label.setText(f'Models File: {models_path}');
            self.models_file_label.setStyleSheet("")

    def set_status(self, status_enum):
        self.status_label.setText(status_enum.label)
        self.status_indicator.setStyleSheet(
            f"background-color: {status_enum.color}; border-radius: 10px; min-width: 20px; min-height: 20px;")

    def update_button_states(self, can_load, is_running):
        # If tuning is active, this method yields control to set_tuning_mode
        if self._is_tuning:
            return

        self.load_button.setEnabled(can_load)
        self.unload_button.setEnabled(is_running)
        self.tuning_wizard_button.setEnabled(can_load)

    def populate_dropdown(self, model_names):
        self.model_dropdown.blockSignals(True)
        self.model_dropdown.clear()
        if model_names: self.model_dropdown.addItems(model_names)
        self.model_dropdown.blockSignals(False)

    def set_dropdown_index(self, index):
        self.model_dropdown.blockSignals(True)
        self.model_dropdown.setCurrentIndex(index)
        self.model_dropdown.blockSignals(False)

    # Keep the output viewer bounded: once the document grows past this many
    # paragraphs, trim the oldest ones so long server runs don't grow the
    # document (and its reflow cost) without limit.
    MAX_LOG_BLOCKS = 2000

    # Keep the output viewer bounded: long server runs used to grow the
    # document without limit, slowing it down. Once the text grows past the
    # cap, rebuild it keeping only the most recent portion (on a line
    # boundary), so the cost stays flat.
    MAX_LOG_CHARS = 200_000
    TRIM_TARGET = 100_000

    def append_output(self, text):
        scrollbar = self.output_viewer.verticalScrollBar()
        was_at_bottom = scrollbar.value() >= (scrollbar.maximum() - 20)
        old_value = scrollbar.value()

        # Insert as PLAIN text. QTextEdit.append() guesses "rich text" for anything that
        # looks like markup, so engine logs with <think>, <tool_call> or <|im_start|>
        # lost those tags (or broke the formatting of everything after them).
        doc = self.output_viewer.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not doc.isEmpty():
            cursor.insertBlock()
        cursor.insertText(text, QTextCharFormat())
        self._log_chars += len(text)

        if self._log_chars > self.MAX_LOG_CHARS:
            plain = self.output_viewer.toPlainText()
            start = max(0, len(plain) - self.TRIM_TARGET)
            nl = plain.find('\n', start)
            if nl != -1:
                start = nl + 1  # cut on a line boundary
            self.output_viewer.setPlainText(plain[start:])
            self._log_chars = max(0, len(plain) - start)
            # The document shrank; restore only the "stick to bottom" position
            if was_at_bottom:
                scrollbar.setValue(scrollbar.maximum())
            return

        if was_at_bottom:
            scrollbar.setValue(scrollbar.maximum())
        else:
            scrollbar.setValue(old_value)

    def clear_output(self):
        self._log_chars = 0
        self.output_viewer.clear()

    def show_output_view(self):
        self._set_view(0)