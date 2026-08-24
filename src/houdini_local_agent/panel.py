"""Read-only experimental Houdini Python Panel for the Local Agent service."""

from __future__ import annotations

import json
from typing import Any

import hou
from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from .bridge_check import (
    EXECUTION_CONTEXT_CHANGED_MESSAGE,
    GeneratedPatchContext,
    HoudiniContextChangedError,
    capture_generated_patch_context,
    extract_bridge_check_diagnostics,
    resolve_guarded_execution_root,
    run_bridge_check,
    run_manual_execute,
)
from .check_state import (
    MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
    MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
    MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION,
    MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS,
    MAX_MANUAL_REPAIR_ATTEMPTS,
    CheckLifecycle,
)
from .context_export import (
    export_current_network_context,
    export_selected_upstream_context,
)
from .houdini_capabilities import (
    InstalledSopCapabilityDiscovery,
    affected_planned_sop_type_names,
    capability_summary,
)
from .staged_generation import (
    MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS,
    MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS,
    GenerationPlan,
    StagedGenerationLifecycle,
    is_plan_lifecycle_error,
)
from .presentation import (
    LOCAL_AGENT_URL,
    build_execution_display,
    build_followup_display,
    build_generation_display,
    build_houdini_check_display,
    build_intent_review_display,
    build_local_models_display,
    choose_local_model,
    build_stage_generation_display,
    build_stage_split_display,
    format_service_indicator,
    service_unavailable_message,
)
from .requirements import HdaEnvironment, RequirementSelection
from .service_manager import ServiceStatus, get_local_agent_service_manager


_REQUIREMENT_SETTINGS_PREFIX = "modeling_requirements"
_MODEL_SETTINGS_KEY = "selected_model"
_REQUIREMENT_SETTINGS_ORGANIZATION = "HoudiniLocalAgent"
_REQUIREMENT_SETTINGS_APPLICATION = "ExperimentalPanel"
_CONTROLLER_NULL_TOOLTIP = (
    "Require centralized parameter controls on a wire-free controller Null when appropriate."
)
_CONTEXT_MODE_CURRENT_NETWORK = "current_network"
_CONTEXT_MODE_SELECTED_UPSTREAM = "selected_upstream"
_CURRENT_NETWORK_TOOLTIP = (
    "Use the current SOP network as context. Works for empty networks and from-scratch generation."
)
_SELECTED_UPSTREAM_TOOLTIP = "Use the selected SOP node and its wired upstream dependencies."


def _affected_existing_sop_type_names(
    operations: list[Any], diagnostics: list[dict[str, Any]], parent: Any
) -> list[str]:
    """Read only the NodeType names of existing SOP targets in Bridge errors.

    Planned refs are handled by ``affected_planned_sop_type_names``.  This
    helper resolves only existing ``{"path": ...}`` targets, reads their
    NodeType, and never instantiates or changes a Houdini node.
    """
    names: list[str] = []
    seen: set[str] = set()
    for diagnostic in diagnostics:
        index = diagnostic.get("operation_index")
        if not isinstance(index, int) or not 0 <= index < len(operations):
            continue
        operation = operations[index]
        if not isinstance(operation, dict):
            continue
        references = [operation.get("node")]
        if operation.get("action") == "connect_nodes":
            references.extend([operation.get("source"), operation.get("target")])
        for reference in references:
            path = reference.get("path") if isinstance(reference, dict) else None
            if not isinstance(path, str) or not path:
                continue
            try:
                node = parent.node(path)
                node_type = node.type() if node is not None else None
                category = node_type.category() if node_type is not None else None
                type_name = node_type.name() if node_type is not None else None
                category_name = category.name() if category is not None else None
            except Exception:
                continue
            if category_name != "Sop" or not isinstance(type_name, str) or type_name in seen:
                continue
            seen.add(type_name)
            names.append(type_name)
    return names


def create_panel() -> QtWidgets.QWidget:
    """Create the Python Panel root widget on Houdini's main Qt thread."""
    return HoudiniLocalAgentPanel()


class HoudiniLocalAgentPanel(QtWidgets.QWidget):
    """Generate, validate, review, and explicitly execute Local Agent PATCHes."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("houdini_local_agent_experimental_panel")
        self.setProperty("houdiniStyle", True)
        self._network_manager = QtNetwork.QNetworkAccessManager(self)
        self._generate_reply: QtNetwork.QNetworkReply | None = None
        self._followup_reply: QtNetwork.QNetworkReply | None = None
        self._repair_reply: QtNetwork.QNetworkReply | None = None
        self._review_reply: QtNetwork.QNetworkReply | None = None
        self._models_reply: QtNetwork.QNetworkReply | None = None
        self._check_in_progress = False
        self._proposal_generation = 0
        self._staged_generation: StagedGenerationLifecycle | None = None
        self._houdini_capability_discovery = InstalledSopCapabilityDiscovery(
            hou.sopNodeTypeCategory
        )
        self._check_lifecycle = CheckLifecycle()
        self._service_model: str | None = None
        self._service_available = False
        self._service_state = "unknown"
        self._service_owned_by_session = False
        self._installed_models: list[str] = []
        self._selected_model: str | None = None
        self._settings = QtCore.QSettings(
            _REQUIREMENT_SETTINGS_ORGANIZATION,
            _REQUIREMENT_SETTINGS_APPLICATION,
        )
        self._service_manager = get_local_agent_service_manager()
        self._build_ui()
        self._render_check_lifecycle()
        self._service_manager.status_changed.connect(self._handle_service_status)
        self._handle_service_status(self._service_manager.status)
        self._service_manager.refresh_health()

    def _build_ui(self) -> None:
        root_layout = QtWidgets.QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)

        self.panel_scroll_area = QtWidgets.QScrollArea()
        self.panel_scroll_area.setObjectName("houdini_local_agent_scroll_area")
        self.panel_scroll_area.setWidgetResizable(True)
        self.panel_scroll_area.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.panel_scroll_area.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        root_layout.addWidget(self.panel_scroll_area)

        self.panel_content = QtWidgets.QWidget()
        self.panel_content.setObjectName("houdini_local_agent_panel_content")
        layout = QtWidgets.QVBoxLayout(self.panel_content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        self.panel_scroll_area.setWidget(self.panel_content)

        title = QtWidgets.QLabel("Houdini Local Agent")
        title.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.TitleFont))
        layout.addWidget(title)

        self.agent_status_label = QtWidgets.QLabel()
        self.agent_status_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.agent_status_label.setWordWrap(True)
        service_layout = QtWidgets.QHBoxLayout()
        service_layout.addWidget(self.agent_status_label, 1)
        self.start_service_button = QtWidgets.QPushButton("Start Service")
        self.start_service_button.setAutoDefault(False)
        self.start_service_button.setEnabled(False)
        self.start_service_button.setToolTip(
            "Start the Local Agent service for this Houdini session."
        )
        service_layout.addWidget(self.start_service_button)
        self.stop_service_button = QtWidgets.QPushButton("Stop Service")
        self.stop_service_button.setAutoDefault(False)
        self.stop_service_button.setVisible(False)
        self.stop_service_button.setEnabled(False)
        self.stop_service_button.setToolTip(
            "Stop only the Local Agent service started by this Houdini session."
        )
        service_layout.addWidget(self.stop_service_button)
        layout.addLayout(service_layout)
        self._set_service_indicator("unknown", "Checking Local Agent…")

        model_layout = QtWidgets.QHBoxLayout()
        model_label = QtWidgets.QLabel("Model")
        self.model_selector = QtWidgets.QComboBox()
        self.model_selector.setEditable(False)
        self.model_selector.setEnabled(False)
        self.model_selector.setPlaceholderText("No local models discovered")
        self.model_selector.setToolTip("Local Ollama model used for new proposals.")
        model_layout.addWidget(model_label)
        model_layout.addWidget(self.model_selector, 1)
        layout.addLayout(model_layout)

        context_group = QtWidgets.QGroupBox("Context")
        context_layout = QtWidgets.QFormLayout(context_group)
        self.context_mode = QtWidgets.QComboBox()
        self.context_mode.addItem("Current Network", _CONTEXT_MODE_CURRENT_NETWORK)
        self.context_mode.setItemData(
            0, _CURRENT_NETWORK_TOOLTIP, QtCore.Qt.ItemDataRole.ToolTipRole
        )
        self.context_mode.addItem("Selected + Upstream", _CONTEXT_MODE_SELECTED_UPSTREAM)
        self.context_mode.setItemData(
            1, _SELECTED_UPSTREAM_TOOLTIP, QtCore.Qt.ItemDataRole.ToolTipRole
        )
        self.context_mode.setCurrentIndex(1)
        self._sync_context_mode_tooltip()
        self.context_mode.currentIndexChanged.connect(self._sync_context_mode_tooltip)
        context_layout.addRow("Mode", self.context_mode)
        layout.addWidget(context_group)

        self.requirements_group = QtWidgets.QGroupBox("Requirements")
        requirements_layout = QtWidgets.QGridLayout(self.requirements_group)
        requirements_layout.setHorizontalSpacing(10)
        requirements_layout.setVerticalSpacing(4)
        self.controller_null_requirement = QtWidgets.QCheckBox("Controller NULL")
        self.controller_null_requirement.setToolTip(_CONTROLLER_NULL_TOOLTIP)
        self.comments_requirement = QtWidgets.QCheckBox("Comments")
        self.comments_requirement.setToolTip(
            "Add concise comments for non-obvious module purpose or dependencies."
        )
        self.cleanup_requirement = QtWidgets.QCheckBox("Cleanup")
        self.cleanup_requirement.setToolTip(
            "Remove only clearly obsolete branches affected by this request."
        )
        self.network_boxes_requirement = QtWidgets.QCheckBox("Network Boxes")
        self.network_boxes_requirement.setToolTip(
            "Organize meaningful modules into focused, fitted black Network Boxes."
        )
        self.object_merges_requirement = QtWidgets.QCheckBox("Object Merges")
        self.object_merges_requirement.setToolTip(
            "Prefer Object Merges only for useful module or container boundaries."
        )
        requirement_widgets = (
            ("controller_null", self.controller_null_requirement, 0, 0),
            ("comments", self.comments_requirement, 0, 1),
            ("cleanup", self.cleanup_requirement, 0, 2),
            ("network_boxes", self.network_boxes_requirement, 1, 0),
            ("object_merges", self.object_merges_requirement, 1, 1),
        )
        self._requirement_checkboxes: dict[str, QtWidgets.QCheckBox] = {}
        for key, checkbox, row, column in requirement_widgets:
            self._requirement_checkboxes[key] = checkbox
            checkbox.setChecked(self._load_requirement_setting(key))
            checkbox.toggled.connect(
                lambda checked, setting_key=key: self._save_requirement_setting(
                    setting_key, checked
                )
            )
            requirements_layout.addWidget(checkbox, row, column)
        requirements_layout.setColumnStretch(2, 1)
        layout.addWidget(self.requirements_group)

        request_group = QtWidgets.QGroupBox("Request")
        request_layout = QtWidgets.QVBoxLayout(request_group)
        self.request_editor = QtWidgets.QPlainTextEdit()
        self.request_editor.setPlaceholderText("Add a Transform after this node…")
        self.request_editor.setMinimumHeight(110)
        self.request_editor.setToolTip("Describe the Houdini change to propose.")
        request_layout.addWidget(self.request_editor)
        request_buttons = QtWidgets.QHBoxLayout()
        request_buttons.addStretch(1)
        self.generate_button = QtWidgets.QPushButton("Generate")
        self.generate_button.setDefault(True)
        self.generate_button.setToolTip(
            "Generate and automatically validate a PATCH for the current request."
        )
        request_buttons.addWidget(self.generate_button)
        request_layout.addLayout(request_buttons)
        layout.addWidget(request_group)

        self.patch_group = QtWidgets.QGroupBox("Proposal")
        self.patch_group.setToolTip("Read the exact structured PATCH proposed for execution.")
        patch_layout = QtWidgets.QVBoxLayout(self.patch_group)
        self.patch_output = QtWidgets.QPlainTextEdit()
        self.patch_output.setReadOnly(True)
        self.patch_output.setMinimumHeight(120)
        self.patch_output.setPlaceholderText("Current exact PATCH appears here.")
        self.patch_output.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.patch_output.setFont(
            QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        )
        patch_layout.addWidget(self.patch_output)

        self.proposal_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.proposal_splitter.setObjectName("houdini_local_agent_proposal_splitter")
        self.patch_group.setMinimumHeight(140)
        self.proposal_splitter.addWidget(self.patch_group)

        self.lower_section = QtWidgets.QWidget()
        self.lower_section.setObjectName("houdini_local_agent_lower_section")
        self.lower_section.setMinimumHeight(120)
        lower_layout = QtWidgets.QVBoxLayout(self.lower_section)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        lower_layout.setSpacing(8)

        status_group = QtWidgets.QGroupBox("Status")
        status_group.setToolTip("Shows proposal preparation and execution readiness.")
        status_layout = QtWidgets.QVBoxLayout(status_group)
        self.proposal_status_output = QtWidgets.QLabel(self._check_lifecycle.main_status_text)
        self.proposal_status_output.setWordWrap(True)
        status_layout.addWidget(self.proposal_status_output)
        lower_layout.addWidget(status_group)

        execute_layout = QtWidgets.QHBoxLayout()
        execute_layout.addStretch(1)
        self.execute_button = QtWidgets.QPushButton("Execute")
        self.execute_button.setEnabled(False)
        self.execute_button.setAutoDefault(False)
        self.execute_button.setToolTip(
            "Run a final Classic Bridge preflight, then execute this reviewed PATCH once."
        )
        execute_layout.addWidget(self.execute_button)
        lower_layout.addLayout(execute_layout)

        self.followups_group = QtWidgets.QGroupBox("Next ideas")
        self.followups_group.setToolTip(
            "Optional requests based on the scene after a successful simple execution."
        )
        self.followups_layout = QtWidgets.QVBoxLayout(self.followups_group)
        self.followups_status = QtWidgets.QLabel()
        self.followups_status.setWordWrap(True)
        self.followups_layout.addWidget(self.followups_status)
        self.followups_group.setVisible(False)
        lower_layout.addWidget(self.followups_group)

        self.diagnostics_toggle = QtWidgets.QToolButton()
        self.diagnostics_toggle.setText("Diagnostics")
        self.diagnostics_toggle.setCheckable(True)
        self.diagnostics_toggle.setChecked(False)
        self.diagnostics_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        self.diagnostics_toggle.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.diagnostics_toggle.setToolTip(
            "Show validation, repair, review, service, and execution details."
        )
        lower_layout.addWidget(self.diagnostics_toggle)

        self.diagnostics_content = QtWidgets.QWidget()
        diagnostics_layout = QtWidgets.QVBoxLayout(self.diagnostics_content)
        diagnostics_layout.setContentsMargins(0, 0, 0, 0)
        diagnostics_layout.setSpacing(6)

        self.diagnostics_summary = QtWidgets.QLabel()
        self.diagnostics_summary.setWordWrap(True)
        diagnostics_layout.addWidget(self.diagnostics_summary)

        service_group = QtWidgets.QGroupBox("Service")
        service_layout = QtWidgets.QVBoxLayout(service_group)
        self.service_diagnostics_output = QtWidgets.QPlainTextEdit()
        self.service_diagnostics_output.setReadOnly(True)
        self.service_diagnostics_output.setMinimumHeight(80)
        service_layout.addWidget(self.service_diagnostics_output)
        diagnostics_layout.addWidget(service_group)

        validation_group = QtWidgets.QGroupBox("Local Validation")
        validation_layout = QtWidgets.QVBoxLayout(validation_group)
        self.local_validation_output = QtWidgets.QPlainTextEdit()
        self.local_validation_output.setReadOnly(True)
        self.local_validation_output.setMinimumHeight(90)
        self.local_validation_output.setPlainText("Waiting for generated PATCH.")
        validation_layout.addWidget(self.local_validation_output)
        diagnostics_layout.addWidget(validation_group)

        check_group = QtWidgets.QGroupBox("Houdini Check")
        check_layout = QtWidgets.QVBoxLayout(check_group)
        self.houdini_check_output = QtWidgets.QPlainTextEdit()
        self.houdini_check_output.setReadOnly(True)
        self.houdini_check_output.setMinimumHeight(90)
        self.houdini_check_output.setPlainText(self._check_lifecycle.houdini_check_text)
        check_layout.addWidget(self.houdini_check_output)
        diagnostics_layout.addWidget(check_group)

        validation_progress_group = QtWidgets.QGroupBox("Automatic Preparation")
        validation_progress_layout = QtWidgets.QVBoxLayout(validation_progress_group)
        self.houdini_validation_output = QtWidgets.QPlainTextEdit()
        self.houdini_validation_output.setReadOnly(True)
        self.houdini_validation_output.setMinimumHeight(120)
        self.houdini_validation_output.setPlainText(self._check_lifecycle.auto_validation_text)
        validation_progress_layout.addWidget(self.houdini_validation_output)
        diagnostics_layout.addWidget(validation_progress_group)

        review_group = QtWidgets.QGroupBox("Intent Review")
        review_layout = QtWidgets.QVBoxLayout(review_group)
        self.intent_review_output = QtWidgets.QPlainTextEdit()
        self.intent_review_output.setReadOnly(True)
        self.intent_review_output.setMinimumHeight(90)
        self.intent_review_output.setPlainText(self._check_lifecycle.intent_review_text)
        review_layout.addWidget(self.intent_review_output)
        diagnostics_layout.addWidget(review_group)

        execution_group = QtWidgets.QGroupBox("Execution")
        execution_layout = QtWidgets.QVBoxLayout(execution_group)
        self.execution_output = QtWidgets.QPlainTextEdit()
        self.execution_output.setReadOnly(True)
        self.execution_output.setMinimumHeight(80)
        self.execution_output.setPlainText(self._check_lifecycle.execution_text)
        execution_layout.addWidget(self.execution_output)
        diagnostics_layout.addWidget(execution_group)

        manual_controls = QtWidgets.QHBoxLayout()
        manual_controls.addStretch(1)
        self.check_button = QtWidgets.QPushButton("Check")
        self.check_button.setEnabled(False)
        self.check_button.setToolTip("Run a manual Classic Bridge preflight for the current PATCH.")
        manual_controls.addWidget(self.check_button)
        self.repair_button = QtWidgets.QPushButton("Repair")
        self.repair_button.setEnabled(False)
        self.repair_button.setToolTip("Repair the current PATCH using the displayed diagnostic feedback.")
        manual_controls.addWidget(self.repair_button)
        self.review_button = QtWidgets.QPushButton("Review")
        self.review_button.setEnabled(False)
        self.review_button.setToolTip("Review the checked PATCH against the original request and requirements.")
        manual_controls.addWidget(self.review_button)
        diagnostics_layout.addLayout(manual_controls)
        self.diagnostics_content.setVisible(False)
        lower_layout.addWidget(self.diagnostics_content)

        self.proposal_splitter.addWidget(self.lower_section)
        self.proposal_splitter.setChildrenCollapsible(False)
        self.proposal_splitter.setCollapsible(0, False)
        self.proposal_splitter.setCollapsible(1, False)
        self.proposal_splitter.setStretchFactor(0, 3)
        self.proposal_splitter.setStretchFactor(1, 1)
        self.proposal_splitter.setSizes([360, 240])
        layout.addWidget(self.proposal_splitter, 1)

        self.generate_button.clicked.connect(self._generate)
        self.check_button.clicked.connect(self._schedule_check)
        self.repair_button.clicked.connect(self._repair)
        self.review_button.clicked.connect(self._review)
        self.execute_button.clicked.connect(self._schedule_execute)
        self.diagnostics_toggle.toggled.connect(self._toggle_diagnostics)
        self.start_service_button.clicked.connect(self._start_service)
        self.stop_service_button.clicked.connect(self._stop_service)
        self.model_selector.currentIndexChanged.connect(self._save_selected_model)

    def _toggle_diagnostics(self, expanded: bool) -> None:
        self.diagnostics_content.setVisible(expanded)
        self.diagnostics_toggle.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow
        )

    def _sync_context_mode_tooltip(self, _index: int | None = None) -> None:
        """Keep the compact selector's tooltip aligned with its current mode."""
        tooltip = self.context_mode.currentData(QtCore.Qt.ItemDataRole.ToolTipRole)
        self.context_mode.setToolTip(tooltip if isinstance(tooltip, str) else "")

    def _load_requirement_setting(self, key: str) -> bool:
        """Read one compact Local Agent preference without a wider settings framework."""
        value = self._settings.value("%s/%s" % (_REQUIREMENT_SETTINGS_PREFIX, key), False)
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    def _save_requirement_setting(self, key: str, checked: bool) -> None:
        self._settings.setValue("%s/%s" % (_REQUIREMENT_SETTINGS_PREFIX, key), checked)

    def _load_selected_model(self) -> str | None:
        value = self._settings.value(_MODEL_SETTINGS_KEY, "")
        return value if isinstance(value, str) and value.strip() else None

    def _save_selected_model(self, _index: int) -> None:
        model = self.model_selector.currentText()
        if model in self._installed_models:
            self._selected_model = model
            self._settings.setValue(_MODEL_SETTINGS_KEY, model)

    def _current_modeling_requirements(self) -> RequirementSelection:
        """Capture all explicit selections for the next proposal generation."""
        return RequirementSelection.from_mapping(
            {
                key: checkbox.isChecked()
                for key, checkbox in self._requirement_checkboxes.items()
            }
        )

    def _set_service_indicator(self, state: str, message: str) -> None:
        self.agent_status_label.setText(format_service_indicator(state, message))

    def _set_service_ready(self, model: str, *, owned_by_session: bool = True) -> None:
        self._service_available = True
        self._service_model = model
        self._service_state = "ready"
        self._service_owned_by_session = owned_by_session
        self._set_service_indicator(
            "ready",
            "Local Agent ready%s" % (" (external)" if not owned_by_session else ""),
        )

    def _set_service_unavailable(self) -> None:
        self._service_manager.report_service_unavailable(service_unavailable_message())

    def _set_service_busy(self) -> None:
        self._set_service_indicator("busy", "Local Agent working")

    def _restore_service_indicator(self) -> None:
        if self._service_state == "starting":
            self._set_service_indicator("busy", "Starting Local Agent…")
        elif self._service_state == "stopping":
            self._set_service_indicator("busy", "Stopping Local Agent…")
        elif self._service_state == "stopped":
            self._set_service_indicator("unknown", "Local Agent stopped")
        elif self._service_available and self._service_model:
            self._set_service_ready(
                self._service_model, owned_by_session=self._service_owned_by_session
            )
        elif self._service_state in {"unavailable", "conflict"}:
            self._set_service_indicator("unavailable", "Local Agent unavailable")
        else:
            self._set_service_indicator("unknown", "Checking Local Agent…")

    def _handle_service_status(self, status: ServiceStatus) -> None:
        """Render the one shared session service state without changing proposal state."""
        self._service_state = status.state
        self._service_model = status.model
        self._service_available = status.state == "ready"
        self._service_owned_by_session = status.owned_by_session
        self.service_diagnostics_output.setPlainText(status.diagnostics)
        self.start_service_button.setVisible(
            status.state in {"unavailable", "stopped", "starting", "conflict"}
        )
        self.start_service_button.setText(
            "Starting…" if status.state == "starting" else "Start Service"
        )
        self.start_service_button.setEnabled(status.state in {"unavailable", "stopped"})
        self.stop_service_button.setVisible(
            status.state == "ready" and status.owned_by_session
        )
        self.stop_service_button.setEnabled(
            status.state == "ready" and status.owned_by_session
        )
        if status.state == "ready":
            self._refresh_local_models()
        else:
            self._clear_local_models()
        if not self._operation_in_progress():
            if status.state == "ready" and status.model:
                self._set_service_ready(
                    status.model, owned_by_session=status.owned_by_session
                )
            elif status.state == "starting":
                self._set_service_indicator("busy", "Starting Local Agent…")
            elif status.state == "stopping":
                self._set_service_indicator("busy", "Stopping Local Agent…")
            elif status.state == "stopped":
                self._set_service_indicator("unknown", "Local Agent stopped")
            elif status.state == "conflict":
                self._set_service_indicator("unavailable", status.message)
            elif status.state == "unavailable":
                self._set_service_indicator("unavailable", status.message)
            else:
                self._set_service_indicator("unknown", status.message)
        self._sync_action_buttons()

    def _refresh_local_models(self) -> None:
        """Fetch the service-owned local Ollama inventory after health succeeds."""
        if not self._service_available or self._models_reply is not None:
            return
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/models" % LOCAL_AGENT_URL))
        reply = self._network_manager.get(request)
        self._models_reply = reply
        reply.finished.connect(lambda: self._handle_local_models_reply(reply))

    def _handle_local_models_reply(self, reply: QtNetwork.QNetworkReply) -> None:
        try:
            if reply is not self._models_reply:
                return
            if _http_status(reply) != 200:
                self._clear_local_models()
                if self._check_lifecycle.patch is None:
                    self._set_local_validation(
                        "Local Ollama model discovery failed. Wait for the service, then refresh its health."
                    )
                return
            display = build_local_models_display(_json_reply(reply))
            self._set_local_models(display.models, default_model=display.default_model)
        except (ValueError, json.JSONDecodeError):
            self._clear_local_models()
            if self._check_lifecycle.patch is None:
                self._set_local_validation(
                    "Local Ollama model discovery returned an invalid response."
                )
        finally:
            if self._models_reply is reply:
                self._models_reply = None
            reply.deleteLater()

    def _set_local_models(self, models: list[str], *, default_model: str) -> None:
        """Populate only discovered local names and restore one safe saved choice."""
        self._installed_models = list(models)
        persisted_model = self._load_selected_model()
        selected_model = choose_local_model(
            self._installed_models,
            persisted_model=persisted_model,
            default_model=default_model,
        )
        self.model_selector.blockSignals(True)
        self.model_selector.clear()
        self.model_selector.addItems(self._installed_models)
        if selected_model is not None:
            self.model_selector.setCurrentIndex(self._installed_models.index(selected_model))
        self.model_selector.blockSignals(False)
        self._selected_model = selected_model
        self.model_selector.setEnabled(selected_model is not None and self._service_available)
        if selected_model is None:
            self.model_selector.setToolTip(
                "No local Ollama models are installed. Install one separately, then refresh service health."
            )
            if self._check_lifecycle.patch is None:
                self._set_local_validation(
                    "No local Ollama models are installed. Install one separately with Ollama, then refresh service health."
                )
        else:
            self._settings.setValue(_MODEL_SETTINGS_KEY, selected_model)
            self.model_selector.setToolTip("Local Ollama model used for new proposals.")
        self._sync_action_buttons()

    def _clear_local_models(self) -> None:
        self._installed_models = []
        self._selected_model = None
        self.model_selector.blockSignals(True)
        self.model_selector.clear()
        self.model_selector.blockSignals(False)
        self.model_selector.setEnabled(False)
        self.model_selector.setToolTip("Local Ollama model used for new proposals.")
        self._sync_action_buttons()

    def _start_service(self) -> None:
        """Explicitly request the fixed session-owned Local Agent service launch."""
        if self._action_in_progress():
            return
        self._service_manager.start_service()

    def _stop_service(self) -> None:
        """Explicitly stop only the Local Agent process owned by this session."""
        if self._action_in_progress():
            return
        self._service_manager.stop_service()

    def _generate(self) -> None:
        if self._action_in_progress() or not self._service_available:
            if not self._service_available:
                self._set_local_validation(
                    "Start the Local Agent service and wait for its health check before generating."
                )
            return
        selected_model = self._selected_model
        if selected_model is None:
            self._set_local_validation(
                "No local Ollama model is selected. Install a model separately, then refresh service health."
            )
            return
        request_text = self.request_editor.toPlainText().strip()
        if not request_text:
            self._set_local_validation("Enter a request before generating a Local Agent PATCH.")
            return

        self._proposal_generation += 1
        proposal_generation = self._proposal_generation
        requirements = self._current_modeling_requirements()
        self._check_lifecycle.begin_generation()
        self._staged_generation = None
        self._clear_followups()
        self.patch_output.clear()
        self._set_local_validation("Generating one complete bounded PATCH…")
        self._render_check_lifecycle()

        try:
            self._require_main_thread()
            generated_context = self._capture_generated_patch_context()
            context_mode = self._current_context_mode()
            context = self._capture_generation_context(context_mode)
            proposal_scope = {
                "context_mode": context_mode,
                "root_path": generated_context.network_path,
                "root_category": generated_context.network_category,
            }
        except Exception as error:
            self._set_local_validation(str(error))
            self._check_lifecycle.finish_auto_preparation_failure(
                str(error), allow_manual_repair=False
            )
            self._render_check_lifecycle()
            return

        payload = json.dumps(
            {
                "context": context,
                "request": request_text,
                "requirements": requirements.to_dict(),
                "proposal_scope": proposal_scope,
                "model": selected_model,
            }
        ).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/generate" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._generate_reply = reply
        self._set_generate_busy(True, "Generating a complete PATCH with the selected local model…")
        reply.finished.connect(
            lambda: self._handle_generate_reply(
                reply,
                generated_context,
                context,
                context_mode,
                request_text,
                requirements,
                None,
                proposal_scope,
                selected_model,
                proposal_generation,
            )
        )

    def _capture_generated_patch_context(self) -> GeneratedPatchContext:
        try:
            from houdini_chat_bridge.context import inspect_current_context
        except ImportError as error:
            raise RuntimeError(
                "Classic Houdini Chat Bridge context export is unavailable. "
                "Install its development package before generating."
            ) from error
        return capture_generated_patch_context(
            inspect_current_context=inspect_current_context,
            resolve_node=hou.node,
        )

    def _capture_selected_upstream_context(self) -> str:
        """Use the Classic Bridge's read-only context/export API unchanged."""
        try:
            from houdini_chat_bridge.context import (
                inspect_selected_nodes,
                inspect_upstream_network,
            )
            from houdini_chat_bridge.formatting import format_context_for_chatgpt
        except ImportError as error:
            raise RuntimeError(
                "Classic Houdini Chat Bridge context export is unavailable. "
                "Install its development package before generating."
            ) from error

        return export_selected_upstream_context(
            inspect_selected_nodes=inspect_selected_nodes,
            resolve_node=hou.node,
            inspect_upstream_network=inspect_upstream_network,
            format_context=format_context_for_chatgpt,
        )

    def _current_context_mode(self) -> str:
        """Return the selected mode identifier, retaining the historic focused default."""
        mode = self.context_mode.currentData()
        return (
            _CONTEXT_MODE_CURRENT_NETWORK
            if mode == _CONTEXT_MODE_CURRENT_NETWORK
            else _CONTEXT_MODE_SELECTED_UPSTREAM
        )

    def _capture_generation_context(self, context_mode: str | None = None) -> str:
        """Export the explicitly chosen read-only context without changing modes."""
        if (context_mode or self._current_context_mode()) == _CONTEXT_MODE_CURRENT_NETWORK:
            return self._capture_current_network_context()
        return self._capture_selected_upstream_context()

    def _capture_current_network_context(self) -> str:
        """Use Classic Bridge's whole-current-network inspector, including empty SOPs."""
        try:
            from houdini_chat_bridge.context import inspect_current_network
            from houdini_chat_bridge.formatting import format_context_for_chatgpt
        except ImportError as error:
            raise RuntimeError(
                "Classic Houdini Chat Bridge context export is unavailable. "
                "Install its development package before generating."
            ) from error

        return export_current_network_context(
            inspect_current_network=inspect_current_network,
            format_context=format_context_for_chatgpt,
        )

    def _handle_plan_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        next_action = False
        try:
            if proposal_generation != self._proposal_generation:
                return
            status = _http_status(reply)
            if status != 200:
                response_text = _reply_text(reply)
                message = (
                    "Create-HDA proposal needs attention.\n%s"
                    % _structured_error_detail(response_text)
                    if _is_invalid_hda_stage_plan_error(response_text)
                    else _operation_error_message(
                        "Planning", status, response_text, reply.errorString()
                    )
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                self._check_lifecycle.finish_auto_preparation_failure(
                    message, allow_manual_repair=False
                )
                return
            if not self._guard_generated_context(generated_context):
                return
            payload = _json_reply(reply)
            if not isinstance(payload, dict):
                raise ValueError("Plan response must be a JSON object.")
            plan = GenerationPlan.from_payload(payload.get("plan"))
            self._staged_generation = StagedGenerationLifecycle(
                plan=plan,
                requires_hda=original_requirements.create_hda,
            )
            self._check_lifecycle.record_generation_progress(
                self._staged_generation.status_text()
            )
            self._set_local_validation(
                "GENERATION PLAN\n\n%s\n\n%s"
                % (
                    plan.summary,
                    "\n".join(
                        "%d. %s%s"
                        % (
                            index + 1,
                            stage.title,
                            " — %s" % stage.role if stage.role != "general" else "",
                        )
                        for index, stage in enumerate(plan.stages)
                    ),
                )
            )
            next_action = True
        except (ValueError, json.JSONDecodeError) as error:
            message = "Planning failed.\nCould not display the Local Agent plan: %s" % error
            self._set_local_validation(message)
            self._check_lifecycle.finish_auto_preparation_failure(
                message, allow_manual_repair=False
            )
        finally:
            self._generate_reply = None
            self._set_generate_busy(False)
            self._render_check_lifecycle()
            if next_action:
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_next_generation_stage(
                        generated_context=generated_context,
                        original_context=original_context,
                        original_context_mode=original_context_mode,
                        original_request=original_request,
                        original_requirements=original_requirements,
                        original_hda_environment=original_hda_environment,
                        proposal_generation=proposal_generation,
                    ),
                )
            reply.deleteLater()

    def _start_next_generation_stage(
        self,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or self._operation_in_progress()
        ):
            return
        if staged.complete:
            self._finalize_staged_generation(
                generated_context=generated_context,
                original_context=original_context,
                original_context_mode=original_context_mode,
                original_request=original_request,
                original_requirements=original_requirements,
                original_hda_environment=original_hda_environment,
                proposal_generation=proposal_generation,
            )
            return
        if not self._guard_generated_context(generated_context):
            self._staged_generation = None
            return
        self._post_stage_request(
            endpoint="generate-stage",
            generated_context=generated_context,
            original_context=original_context,
            original_context_mode=original_context_mode,
            original_request=original_request,
            original_requirements=original_requirements,
            original_hda_environment=original_hda_environment,
            proposal_generation=proposal_generation,
            stage_operations=None,
            semantic_errors=None,
        )

    def _start_stage_semantic_repair(
        self,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
        stage_operations: list[Any],
        semantic_errors: list[str],
    ) -> None:
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or self._operation_in_progress()
        ):
            return
        try:
            attempt = staged.begin_stage_semantic_repair()
        except RuntimeError:
            stage = staged.current_stage
            title = stage.title if stage is not None else "Current"
            self._check_lifecycle.finish_auto_preparation_failure(
                'Stage "%s" could not produce a valid PATCH fragment.' % title,
                allow_manual_repair=False,
            )
            self._render_check_lifecycle()
            return
        self._check_lifecycle.record_generation_progress(staged.status_text())
        self._render_check_lifecycle()
        self._post_stage_request(
            endpoint="repair-stage",
            generated_context=generated_context,
            original_context=original_context,
            original_context_mode=original_context_mode,
            original_request=original_request,
            original_requirements=original_requirements,
            original_hda_environment=original_hda_environment,
            proposal_generation=proposal_generation,
            stage_operations=stage_operations,
            semantic_errors=semantic_errors,
            repair_attempt=attempt,
        )

    def _start_stage_split(
        self,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        """Re-plan only one stage after both of its bounded outputs truncated."""
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or self._operation_in_progress()
        ):
            return
        if not self._guard_generated_context(generated_context):
            self._staged_generation = None
            return
        stage = staged.current_stage
        if stage is None:
            return
        try:
            staged.begin_stage_split()
        except RuntimeError as error:
            self._set_local_validation(str(error))
            self._check_lifecycle.finish_auto_preparation_failure(
                'Stage "%s" could not be divided into smaller PATCH fragments.' % stage.title,
                allow_manual_repair=False,
            )
            self._render_check_lifecycle()
            return
        payload = json.dumps(
            {
                "context": original_context,
                "request": original_request,
                "requirements": original_requirements.to_dict(),
                "hda_environment": (
                    original_hda_environment.to_dict()
                    if original_hda_environment is not None
                    else None
                ),
                "plan": staged.plan.to_dict(),
                "stage": staged.stage_payload(),
                "previous_operations": staged.accepted_operations,
                "hda_asset_ref": staged.hda_asset_ref,
            }
        ).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/split-stage" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._generate_reply = reply
        self._check_lifecycle.record_generation_progress(staged.status_text())
        self._set_generate_busy(True, "Dividing stage %d/%d: %s" % (
            staged.current_stage_index + 1,
            staged.stage_count,
            stage.title,
        ))
        reply.finished.connect(
            lambda: self._handle_stage_split_reply(
                reply,
                generated_context=generated_context,
                original_context=original_context,
                original_context_mode=original_context_mode,
                original_request=original_request,
                original_requirements=original_requirements,
                original_hda_environment=original_hda_environment,
                proposal_generation=proposal_generation,
            )
        )

    def _post_stage_request(
        self,
        *,
        endpoint: str,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
        stage_operations: list[Any] | None,
        semantic_errors: list[str] | None,
        repair_attempt: int | None = None,
    ) -> None:
        staged = self._staged_generation
        if staged is None or staged.current_stage is None:
            return
        stage = staged.current_stage
        payload_data: dict[str, Any] = {
            "context": original_context,
            "request": original_request,
            "requirements": original_requirements.to_dict(),
            "hda_environment": (
                original_hda_environment.to_dict()
                if original_hda_environment is not None
                else None
            ),
            "plan": staged.plan.to_dict(),
            "stage": staged.stage_payload(),
            "previous_operations": staged.accepted_operations,
            "hda_asset_ref": staged.hda_asset_ref,
        }
        if endpoint == "repair-stage":
            payload_data["stage_operations"] = stage_operations or []
            payload_data["errors"] = semantic_errors or []
        payload = json.dumps(payload_data).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/%s" % (LOCAL_AGENT_URL, endpoint)))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._generate_reply = reply
        verb = "Repairing" if endpoint == "repair-stage" else "Generating"
        self._set_generate_busy(
            True,
            "%s stage %d/%d: %s%s"
            % (
                verb,
                staged.current_stage_index + 1,
                staged.stage_count,
                stage.title,
                " (semantic repair %d/%d)" % (
                    repair_attempt,
                    MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS,
                )
                if repair_attempt is not None
                else "",
            ),
        )
        reply.finished.connect(
            lambda: self._handle_stage_reply(
                reply,
                generated_context=generated_context,
                original_context=original_context,
                original_context_mode=original_context_mode,
                original_request=original_request,
                original_requirements=original_requirements,
                original_hda_environment=original_hda_environment,
                proposal_generation=proposal_generation,
            )
        )

    def _handle_stage_split_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        start_next_stage = False
        try:
            staged = self._staged_generation
            if proposal_generation != self._proposal_generation or staged is None:
                return
            status = _http_status(reply)
            if status != 200:
                message = _operation_error_message(
                    "Stage split", status, _reply_text(reply), reply.errorString()
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                stage = staged.current_stage
                self._check_lifecycle.finish_auto_preparation_failure(
                    'Stage "%s" could not be divided into smaller PATCH fragments.\n%s'
                    % (stage.title if stage is not None else "Current", message),
                    allow_manual_repair=False,
                )
                return
            if not self._guard_generated_context(generated_context):
                self._staged_generation = None
                return
            display = build_stage_split_display(_json_reply(reply))
            parent_stage = staged.current_stage
            staged.replace_current_stage(
                parent_stage_id=display.parent_stage_id,
                stages=display.stages,
            )
            self._set_local_validation(
                "STAGE DIVIDED\n\n%s was divided into %d smaller steps. "
                "Earlier accepted PATCH operations remain unchanged."
                % (
                    parent_stage.title if parent_stage is not None else display.parent_stage_id,
                    len(display.stages),
                )
            )
            self._check_lifecycle.record_generation_progress(staged.status_text())
            start_next_stage = True
        except (ValueError, RuntimeError, json.JSONDecodeError) as error:
            message = "Stage split failed.\nCould not display the Local Agent response: %s" % error
            self._set_local_validation(message)
            self._check_lifecycle.finish_auto_preparation_failure(
                message, allow_manual_repair=False
            )
        finally:
            self._generate_reply = None
            self._set_generate_busy(False)
            self._render_check_lifecycle()
            if start_next_stage:
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_next_generation_stage(
                        generated_context=generated_context,
                        original_context=original_context,
                        original_context_mode=original_context_mode,
                        original_request=original_request,
                        original_requirements=original_requirements,
                        original_hda_environment=original_hda_environment,
                        proposal_generation=proposal_generation,
                    ),
                )
            reply.deleteLater()

    def _handle_stage_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        next_action: str | None = None
        repair_operations: list[Any] | None = None
        repair_errors: list[str] | None = None
        try:
            staged = self._staged_generation
            if proposal_generation != self._proposal_generation or staged is None:
                return
            status = _http_status(reply)
            if status != 200:
                response_text = _reply_text(reply)
                if _is_output_truncated_error(response_text) and staged.can_split_current_stage:
                    self._set_local_validation(
                        "Stage output reached both bounded limits. Dividing this stage into smaller steps…"
                    )
                    next_action = "split_stage"
                    return
                message = _operation_error_message(
                    "Stage generation", status, response_text, reply.errorString()
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                stage = staged.current_stage
                self._check_lifecycle.finish_auto_preparation_failure(
                    'Stage "%s" could not produce a valid PATCH fragment.\n%s'
                    % (stage.title if stage is not None else "Current", message),
                    allow_manual_repair=False,
                )
                return
            if not self._guard_generated_context(generated_context):
                self._staged_generation = None
                return
            display = build_stage_generation_display(_json_reply(reply))
            stage_number = staged.current_stage_index + 1
            accepted = staged.accept_fragment(
                stage_id=display.stage_id,
                operations=display.operations,
                semantic_errors=display.semantic_errors,
            )
            self._set_local_validation(
                "STAGE %d/%d\n%s\n\nLOCAL SEMANTIC VALIDATION\n%s"
                % (
                    stage_number,
                    staged.stage_count,
                    display.message,
                    "✓ Cumulative PATCH passed"
                    if accepted
                    else "✗ " + "\n✗ ".join(display.semantic_errors),
                )
            )
            self.patch_output.setPlainText(
                json.dumps(staged.accepted_operations, indent=2, sort_keys=True, ensure_ascii=False)
            )
            self._check_lifecycle.record_generation_progress(staged.status_text())
            if accepted:
                next_action = "next_stage" if not staged.complete else "finalize"
            else:
                repair_operations = display.operations
                repair_errors = display.semantic_errors
                if is_plan_lifecycle_error(display.semantic_errors):
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Invalid HDA lifecycle plan. Stage-local repair cannot safely "
                        "move work across the accepted conversion boundary.",
                        allow_manual_repair=False,
                    )
                elif staged.stage_semantic_repair_attempts < MAX_STAGE_SEMANTIC_REPAIR_ATTEMPTS:
                    next_action = "repair_stage"
                else:
                    stage = staged.current_stage
                    self._check_lifecycle.finish_auto_preparation_failure(
                        'Stage "%s" could not produce a valid PATCH fragment.'
                        % (stage.title if stage is not None else "Current"),
                        allow_manual_repair=False,
                    )
        except (ValueError, json.JSONDecodeError) as error:
            message = "Stage generation failed.\nCould not display the Local Agent response: %s" % error
            self._set_local_validation(message)
            self._check_lifecycle.finish_auto_preparation_failure(
                message, allow_manual_repair=False
            )
        finally:
            self._generate_reply = None
            self._set_generate_busy(False)
            self._render_check_lifecycle()
            if next_action == "next_stage":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_next_generation_stage(
                        generated_context=generated_context,
                        original_context=original_context,
                        original_context_mode=original_context_mode,
                        original_request=original_request,
                        original_requirements=original_requirements,
                        original_hda_environment=original_hda_environment,
                        proposal_generation=proposal_generation,
                    ),
                )
            elif next_action == "finalize":
                self._finalize_staged_generation(
                    generated_context=generated_context,
                    original_context=original_context,
                    original_context_mode=original_context_mode,
                    original_request=original_request,
                    original_requirements=original_requirements,
                    original_hda_environment=original_hda_environment,
                    proposal_generation=proposal_generation,
                )
            elif next_action == "repair_stage" and repair_operations is not None and repair_errors is not None:
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_stage_semantic_repair(
                        generated_context=generated_context,
                        original_context=original_context,
                        original_context_mode=original_context_mode,
                        original_request=original_request,
                        original_requirements=original_requirements,
                        original_hda_environment=original_hda_environment,
                        proposal_generation=proposal_generation,
                        stage_operations=repair_operations,
                        semantic_errors=repair_errors,
                    ),
                )
            elif next_action == "split_stage":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_stage_split(
                        generated_context=generated_context,
                        original_context=original_context,
                        original_context_mode=original_context_mode,
                        original_request=original_request,
                        original_requirements=original_requirements,
                        original_hda_environment=original_hda_environment,
                        proposal_generation=proposal_generation,
                    ),
                )
            reply.deleteLater()

    def _finalize_staged_generation(
        self,
        *,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        proposal_generation: int,
    ) -> None:
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or not staged.complete
            or not self._guard_generated_context(generated_context)
        ):
            return
        assembled_patch = list(staged.accepted_operations)
        self.patch_output.setPlainText(
            json.dumps(assembled_patch, indent=2, sort_keys=True, ensure_ascii=False)
        )
        self._set_local_validation(
            "STAGED GENERATION\n\n✓ All %d stage(s) completed\n"
            "✓ Final cumulative Local Semantic Validation passed"
            % staged.stage_count
        )
        self._check_lifecycle.record_generated_patch(
            assembled_patch,
            generated_context,
            original_context=original_context,
            original_context_mode=original_context_mode,
            original_request=original_request,
            original_requirements=original_requirements,
            original_hda_environment=original_hda_environment,
            semantic_errors=[],
        )
        self._render_check_lifecycle()
        self._queue_auto_bridge_validation(
            origin="generated",
            proposal_generation=proposal_generation,
        )

    def _handle_generate_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_context_mode: str,
        original_request: str,
        original_requirements: RequirementSelection,
        original_hda_environment: HdaEnvironment | None,
        original_proposal_scope: dict[str, str],
        original_model: str,
        proposal_generation: int,
    ) -> None:
        try:
            if proposal_generation != self._proposal_generation:
                return
            status = _http_status(reply)
            if status != 200:
                response_text = _reply_text(reply)
                message = (
                    "Generation exceeded the simple PATCH output budget. "
                    "Break the request into smaller modeling requests and Generate again."
                    if _is_output_truncated_error(response_text)
                    else _operation_error_message(
                        "Generation", status, response_text, reply.errorString()
                    )
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                self._check_lifecycle.finish_auto_preparation_failure(
                    message, allow_manual_repair=False
                )
                return

            if not self._guard_generated_context(generated_context):
                return
            display = build_generation_display(_json_reply(reply))
            self.patch_output.setPlainText(display.patch_text)
            self._set_local_validation(display.status_text)
            self._check_lifecycle.record_generated_patch(
                display.patch,
                generated_context,
                original_context=original_context,
                original_context_mode=original_context_mode,
                original_proposal_scope=original_proposal_scope,
                original_request=original_request,
                original_model=original_model,
                original_requirements=original_requirements,
                original_hda_environment=original_hda_environment,
                semantic_errors=display.semantic_errors,
            )
            self._render_check_lifecycle()
            if display.has_semantic_errors:
                self._queue_auto_semantic_repair(
                    origin="generated",
                    proposal_generation=proposal_generation,
                )
                return
            self._queue_auto_bridge_validation(
                origin="generated",
                proposal_generation=proposal_generation,
            )
        except (ValueError, json.JSONDecodeError) as error:
            message = "Generation failed.\nCould not display the Local Agent response: %s" % error
            self._set_local_validation(message)
            self._check_lifecycle.finish_auto_preparation_failure(
                message, allow_manual_repair=False
            )
        finally:
            self._generate_reply = None
            self._set_generate_busy(False)
            self._render_check_lifecycle()
            reply.deleteLater()

    def _schedule_check(
        self,
        *,
        automatic: bool = False,
        proposal_generation: int | None = None,
    ) -> None:
        generation = self._proposal_generation if proposal_generation is None else proposal_generation
        if generation != self._proposal_generation or self._operation_in_progress():
            return
        if automatic:
            if not self._check_lifecycle.auto_validation_active:
                return
        elif self._action_in_progress():
            return
        if not self._check_lifecycle.can_check:
            return
        proposal_revision = self._check_lifecycle.proposal_revision
        if automatic:
            self._check_lifecycle.begin_auto_bridge_check()
        self._check_lifecycle.begin_check()
        self._check_in_progress = True
        self._set_check_busy(True)
        self.houdini_check_output.setPlainText("Running Classic Bridge preflight…")
        QtCore.QTimer.singleShot(
            0,
            lambda: self._run_check(
                automatic=automatic,
                proposal_generation=generation,
                proposal_revision=proposal_revision,
            ),
        )

    def _run_check(
        self,
        *,
        automatic: bool,
        proposal_generation: int,
        proposal_revision: int,
    ) -> None:
        next_action: str | None = None
        bridge_repair_stage_id: str | None = None
        bridge_repair_diagnostics: list[Any] = []
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
                return
            # A queued or directly invoked Check must never bypass the local
            # semantic gate.  Normal scheduling already enforces this, but the
            # guard keeps Classic Bridge out of every invalid direct lineage.
            if self._check_lifecycle.local_semantic_errors:
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Local Semantic Validation must pass before Bridge Check.",
                        allow_manual_repair=False,
                    )
                return
            self._require_main_thread()
            generated_context = self._check_lifecycle.generated_context
            patch = self._check_lifecycle.patch
            if generated_context is None or patch is None:
                return
            from houdini_chat_bridge.context import inspect_current_context
            from houdini_chat_bridge.executor import execute_operations

            parent = resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=inspect_current_context,
                resolve_node=hou.node,
            )
            result = run_bridge_check(
                parent=parent,
                patch=patch,
                execute_operations=execute_operations,
            )
            display = build_houdini_check_display(result)
            diagnostics = (
                extract_bridge_check_diagnostics(result) if not display.passed else []
            )
            self._check_lifecycle.record_check_result(
                display.status_text,
                passed=display.passed,
                diagnostics=[
                    {
                        "operation_index": diagnostic.operation_index,
                        **({"action": diagnostic.action} if diagnostic.action else {}),
                        "message": diagnostic.message,
                    }
                    for diagnostic in diagnostics
                ],
            )
            if automatic:
                self._check_lifecycle.record_auto_bridge_check_result(
                    display.status_text,
                    passed=display.passed,
                )
                if display.passed:
                    next_action = "review"
                else:
                    staged = self._staged_generation
                    if staged is not None and staged.complete:
                        operation_indices = [
                            diagnostic.operation_index
                            for diagnostic in diagnostics
                            if diagnostic.operation_index is not None
                        ]
                        stage = staged.earliest_stage_for_operation_indices(operation_indices)
                        if stage is None:
                            self._check_lifecycle.finish_auto_preparation_failure(
                                "Classic Bridge reported a failure that could not be mapped to a generated stage."
                            )
                        elif not staged.can_repair_bridge_stage(stage.id):
                            self._check_lifecycle.finish_auto_preparation_failure(
                                'Automatic Stage Bridge Repair limit reached for "%s".'
                                % stage.title
                            )
                        elif not self._check_lifecycle.can_auto_stage_bridge_repair:
                            self._check_lifecycle.finish_auto_preparation_failure(
                                self._check_lifecycle.auto_repair_limit_detail("bridge_check")
                            )
                        else:
                            bridge_repair_stage_id = stage.id
                            bridge_repair_diagnostics = [
                                diagnostic
                                for diagnostic in diagnostics
                                if staged.stage_for_operation_index(
                                    diagnostic.operation_index
                                )
                                == stage
                            ]
                            self._check_lifecycle.record_stage_bridge_mapping(
                                stage_title=stage.title,
                                operation_indices=[
                                    diagnostic.operation_index
                                    for diagnostic in bridge_repair_diagnostics
                                    if diagnostic.operation_index is not None
                                ],
                            )
                            next_action = "stage_bridge_repair"
                    elif self._check_lifecycle.can_auto_bridge_repair:
                        next_action = "repair"
                    else:
                        self._check_lifecycle.finish_auto_preparation_failure(
                            self._check_lifecycle.auto_repair_limit_detail("bridge_check")
                        )
        except HoudiniContextChangedError as error:
            self._check_lifecycle.invalidate_for_context_change(str(error))
        except Exception as error:
            error_text = "✗ Houdini Check could not run\n\n%s" % error
            self._check_lifecycle.record_check_result(error_text, passed=False)
            if automatic:
                self._check_lifecycle.record_auto_bridge_check_result(error_text, passed=False)
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Bridge Check could not run."
                )
        finally:
            self._check_in_progress = False
            self._set_check_busy(False)
            self._render_check_lifecycle()
            if next_action == "repair":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_repair(
                        automatic=True,
                        proposal_generation=proposal_generation,
                    ),
                )
            elif (
                next_action == "stage_bridge_repair"
                and bridge_repair_stage_id is not None
                and bridge_repair_diagnostics
            ):
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_stage_bridge_repair(
                        stage_id=bridge_repair_stage_id,
                        diagnostics=bridge_repair_diagnostics,
                        proposal_generation=proposal_generation,
                    ),
                )
            elif next_action == "review":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._review(
                        automatic=True,
                        proposal_generation=proposal_generation,
                    ),
                )

    def _schedule_execute(self) -> None:
        """Start the only user-triggered path that can mutate Houdini."""
        if self._action_in_progress() or not self._check_lifecycle.can_execute:
            return
        try:
            proposal_revision = self._check_lifecycle.begin_execution()
        except RuntimeError as error:
            self._set_local_validation(str(error))
            return
        proposal_generation = self._proposal_generation
        self._set_execute_busy(True)
        self.execution_output.setPlainText("Running final Classic Bridge preflight…")
        QtCore.QTimer.singleShot(
            0,
            lambda: self._run_execute(
                proposal_generation=proposal_generation,
                proposal_revision=proposal_revision,
            ),
        )

    def _run_execute(self, *, proposal_generation: int, proposal_revision: int) -> None:
        """Final dry-run and one Classic Bridge execution in Houdini's UI thread."""
        successful_execution = False
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_execution(proposal_revision)
            ):
                return
            self._require_main_thread()
            generated_context = self._check_lifecycle.generated_context
            patch = self._check_lifecycle.patch
            if generated_context is None or patch is None:
                return
            from houdini_chat_bridge.executor import execute_operations

            def resolve_current_execution_root() -> Any:
                return resolve_guarded_execution_root(
                    generated_context,
                    inspect_current_context=self._classic_current_context_inspector(),
                    resolve_node=hou.node,
                )

            run = run_manual_execute(
                patch=patch,
                resolve_execution_root=resolve_current_execution_root,
                execute_operations=execute_operations,
            )
            final_check = build_houdini_check_display(run.preflight_result)
            if not final_check.passed:
                self._check_lifecycle.record_execution_preflight_failure(final_check.status_text)
                return
            if run.execution_result is None:
                raise RuntimeError("Classic Bridge returned no execution result after final preflight.")
            display = build_execution_display(run.execution_result)
            if display.passed:
                self._check_lifecycle.record_execution_success(display.status_text)
                successful_execution = True
            else:
                self._check_lifecycle.record_execution_failure(display.status_text)
        except HoudiniContextChangedError:
            self._check_lifecycle.invalidate_for_context_change(
                EXECUTION_CONTEXT_CHANGED_MESSAGE
            )
        except Exception as error:
            self._check_lifecycle.record_execution_failure(
                "EXECUTION\n\n✗ Execution failed\n\n%s" % error
            )
        finally:
            self._set_execute_busy(False)
            self._render_check_lifecycle()
            if successful_execution:
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._request_followups(proposal_generation=proposal_generation),
                )

    def _repair(self) -> None:
        """Manually repair the current explicit diagnosis."""
        self._start_repair(
            automatic=False,
            proposal_generation=self._proposal_generation,
        )

    def _request_followups(self, *, proposal_generation: int) -> None:
        """Read the post-execution scene before asking for optional simple next ideas."""
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or not staged.is_simple
            or not self._check_lifecycle.execution_succeeded
        ):
            return
        try:
            self._require_main_thread()
            context = self._capture_generation_context(
                self._check_lifecycle.original_context_mode
            )
            original_request = self._check_lifecycle.original_request
            original_requirements = self._check_lifecycle.original_requirements
            original_model = self._check_lifecycle.original_model
            patch = self._check_lifecycle.patch
            if (
                original_request is None
                or original_requirements is None
                or original_model is None
                or patch is None
            ):
                raise RuntimeError("The executed proposal no longer has complete follow-up context.")
        except Exception:
            self._show_followups_unavailable()
            return
        payload = json.dumps(
            {
                "context": context,
                "request": original_request,
                "requirements": original_requirements.to_dict(),
                "model": original_model,
                "patch": patch,
            }
        ).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/followups" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._followup_reply = reply
        self.followups_group.setVisible(True)
        self.followups_status.setText("Finding next ideas…")
        reply.finished.connect(
            lambda: self._handle_followups_reply(
                reply,
                proposal_generation=proposal_generation,
            )
        )

    def _handle_followups_reply(
        self, reply: QtNetwork.QNetworkReply, *, proposal_generation: int
    ) -> None:
        try:
            if proposal_generation != self._proposal_generation:
                return
            status = _http_status(reply)
            if status != 200:
                if status is None:
                    self._set_service_unavailable()
                self._show_followups_unavailable()
                return
            display = build_followup_display(_json_reply(reply))
            self._render_followups(display.suggestions)
        except (ValueError, json.JSONDecodeError):
            self._show_followups_unavailable()
        finally:
            self._followup_reply = None
            reply.deleteLater()

    def _render_followups(self, suggestions: list[tuple[str, str]]) -> None:
        self._clear_followups(clear_group=False)
        self.followups_group.setVisible(True)
        if not suggestions:
            self.followups_status.setText("No additional ideas right now.")
            return
        self.followups_status.setText("Optional — selecting an idea only fills Request.")
        for title, prompt in suggestions:
            button = QtWidgets.QToolButton()
            button.setText(title)
            button.setToolTip(prompt)
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.clicked.connect(
                lambda _checked=False, suggestion=prompt: self._populate_followup_request(
                    suggestion
                )
            )
            self.followups_layout.addWidget(button)

    def _populate_followup_request(self, prompt: str) -> None:
        """Preserve user agency: an idea edits text only and never starts work."""
        self.request_editor.setPlainText(prompt)

    def _show_followups_unavailable(self) -> None:
        self._clear_followups(clear_group=False)
        self.followups_group.setVisible(True)
        self.followups_status.setText("Next ideas unavailable.")

    def _clear_followups(self, *, clear_group: bool = True) -> None:
        while self.followups_layout.count() > 1:
            item = self.followups_layout.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.followups_status.clear()
        if clear_group:
            self.followups_group.setVisible(False)

    def _start_repair(self, *, automatic: bool, proposal_generation: int) -> None:
        if proposal_generation != self._proposal_generation or self._operation_in_progress():
            return
        if automatic:
            if not (
                self._check_lifecycle.can_auto_semantic_repair
                or self._check_lifecycle.can_auto_bridge_repair
                or self._check_lifecycle.can_auto_intent_repair
            ):
                return
        elif self._action_in_progress() or not self._check_lifecycle.can_repair:
            return
        try:
            self._require_main_thread()
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None:
                return
            execution_parent = resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=self._classic_current_context_inspector(),
                resolve_node=hou.node,
            )
            repair_feedback = self._check_lifecycle.repair_feedback
            if repair_feedback is None:
                return
            original_requirements = self._check_lifecycle.original_requirements
            if original_requirements is None:
                raise RuntimeError("The current proposal has no requirement selections.")
            original_model = self._check_lifecycle.original_model
            if original_model is None:
                raise RuntimeError("The current proposal has no frozen local model.")
            original_proposal_scope = self._check_lifecycle.original_proposal_scope
            if original_proposal_scope is None:
                raise RuntimeError("The current proposal has no frozen Houdini scope.")
            original_hda_environment = self._check_lifecycle.original_hda_environment
            if original_requirements.create_hda and original_hda_environment is None:
                raise RuntimeError(
                    "The current Create HDA proposal has no trusted Houdini extension metadata."
                )
            installed_capabilities = []
            if repair_feedback.source == "bridge_check":
                affected_type_names = affected_planned_sop_type_names(
                    self._check_lifecycle.patch,
                    (
                        item.get("operation_index")
                        for item in self._check_lifecycle.bridge_diagnostics
                        if isinstance(item, dict)
                    ),
                )
                affected_type_names.extend(
                    type_name
                    for type_name in _affected_existing_sop_type_names(
                        self._check_lifecycle.patch,
                        self._check_lifecycle.bridge_diagnostics,
                        execution_parent,
                    )
                    if type_name not in affected_type_names
                )
                if affected_type_names:
                    try:
                        installed_capabilities = self._houdini_capability_discovery.discover_many(
                            affected_type_names
                        )
                    except Exception:
                        # Grounding is advisory read-only metadata.  A failed
                        # lookup must not prevent the ordinary direct repair.
                        installed_capabilities = []
                    self._check_lifecycle.record_houdini_capability_grounding(
                        [capability_summary(item) for item in installed_capabilities]
                    )
            proposal_revision = self._check_lifecycle.proposal_revision
            if automatic:
                if repair_feedback.source == "local_semantic_validation":
                    attempt = self._check_lifecycle.begin_auto_semantic_repair()
                    busy_message = "Running automatic Local Semantic Repair %d…" % attempt
                elif repair_feedback.source == "bridge_check":
                    attempt = self._check_lifecycle.begin_auto_bridge_repair()
                    busy_message = "Running automatic Bridge Repair %d…" % attempt
                else:
                    attempt = self._check_lifecycle.begin_auto_intent_repair()
                    busy_message = "Running automatic Intent Repair %d…" % attempt
            else:
                attempt = self._check_lifecycle.begin_repair()
                busy_message = (
                    "Repairing PATCH with real Houdini preflight feedback…"
                    if repair_feedback.source == "bridge_check"
                    else (
                        "Repairing PATCH with local semantic validation feedback…"
                        if repair_feedback.source == "local_semantic_validation"
                        else "Repairing PATCH with Intent Review feedback…"
                    )
                )
            if repair_feedback.source == "local_semantic_validation":
                semantic_payload = repair_feedback.payload
                feedback_payload = {
                    "source": "local_semantic_validation",
                    "errors": (
                        list(semantic_payload.get("errors", []))
                        if isinstance(semantic_payload, dict)
                        else [str(semantic_payload)]
                    ),
                }
            elif repair_feedback.source == "bridge_check":
                feedback_payload = {
                    "source": "bridge_check",
                    "check_error": repair_feedback.payload,
                }
            else:
                feedback_payload = {
                    "source": "intent_review",
                    "houdini_check_passed": True,
                    "intent_review": repair_feedback.payload,
                }
            payload = json.dumps(
                {
                    "context": self._check_lifecycle.original_context,
                    "request": self._check_lifecycle.original_request,
                    "requirements": original_requirements.to_dict(),
                    "model": original_model,
                    "proposal_scope": original_proposal_scope,
                    "hda_environment": (
                        original_hda_environment.to_dict()
                        if original_hda_environment is not None
                        else None
                    ),
                    "patch": self._check_lifecycle.patch,
                    "feedback": feedback_payload,
                    **(
                        {
                            "houdini_capabilities": {
                                "node_types": [
                                    capability.to_dict()
                                    for capability in installed_capabilities
                                ]
                            }
                        }
                        if installed_capabilities
                        else {}
                    ),
                }
            ).encode("utf-8")
        except HoudiniContextChangedError as error:
            self._check_lifecycle.invalidate_for_context_change(str(error))
            self._render_check_lifecycle()
            return
        except Exception as error:
            if automatic:
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Automatic Repair could not start: %s" % error
                )
                self._render_check_lifecycle()
            else:
                self._set_local_validation("Repair could not start: %s" % error)
            return

        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/repair" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._repair_reply = reply
        self._set_repair_busy(True, busy_message)
        reply.finished.connect(
            lambda: self._handle_repair_reply(
                reply,
                attempt,
                automatic=automatic,
                automatic_source=repair_feedback.source if automatic else None,
                proposal_generation=proposal_generation,
                proposal_revision=proposal_revision,
            )
        )

    def _handle_repair_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        attempt: int,
        *,
        automatic: bool,
        automatic_source: str | None,
        proposal_generation: int,
        proposal_revision: int,
    ) -> None:
        next_validation: str | None = None
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
                return
            status = _http_status(reply)
            if status != 200:
                message = _operation_error_message(
                    "Repair request", status, _reply_text(reply), reply.errorString()
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Repair request failed.\n%s" % message
                    )
                return
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None or not self._guard_generated_context(generated_context):
                return

            display = build_generation_display(_json_reply(reply))
            self.patch_output.setPlainText(display.patch_text)
            self._set_local_validation(display.status_text)
            if display.bridge_repair_output_retry is not None:
                normal_budget, expanded_budget = display.bridge_repair_output_retry
                self._check_lifecycle.record_bridge_repair_output_retry(
                    normal_budget=normal_budget,
                    expanded_budget=expanded_budget,
                )
            # A complete-PATCH repair (manual fallback or Intent Repair) has no
            # trustworthy fragment provenance.  Do not route a later Check
            # through stale stage ownership metadata.
            self._staged_generation = None
            repeated_semantic_errors = self._check_lifecycle.record_repaired_patch(
                display.patch,
                semantic_errors=display.semantic_errors,
            )
            if automatic:
                if automatic_source == "local_semantic_validation":
                    self._check_lifecycle.record_auto_semantic_repair_success()
                elif automatic_source == "bridge_check":
                    self._check_lifecycle.record_auto_bridge_repair_success()
                else:
                    self._check_lifecycle.record_auto_intent_repair_success()
            if display.has_semantic_errors:
                if automatic:
                    if repeated_semantic_errors:
                        self._check_lifecycle.finish_auto_preparation_failure(
                            "Semantic repair repeated the same validation errors."
                        )
                        return
                    self._check_lifecycle.start_auto_semantic_repair(origin="repaired")
                    if self._check_lifecycle.can_auto_semantic_repair:
                        next_validation = "semantic_repair"
                    else:
                        self._check_lifecycle.finish_auto_preparation_failure(
                            self._check_lifecycle.auto_repair_limit_detail(
                                "local_semantic_validation"
                            )
                        )
                return
            if automatic:
                if automatic_source == "local_semantic_validation":
                    self._check_lifecycle.record_auto_semantic_validation_passed()
                    next_validation = "bridge_validation"
                elif automatic_source == "bridge_check":
                    next_validation = "bridge_check"
                else:
                    next_validation = "bridge_validation"
            else:
                next_validation = "bridge_validation"
        except (ValueError, json.JSONDecodeError) as error:
            message = "Repair request failed.\nCould not display the repaired PATCH: %s" % error
            self._set_local_validation(message)
            if automatic:
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Automatic Repair returned an invalid response.\n%s" % message
                )
        finally:
            self._repair_reply = None
            self._check_lifecycle.finish_repair_request()
            self._set_repair_busy(False)
            self._render_check_lifecycle()
            if next_validation == "semantic_repair":
                self._queue_auto_semantic_repair(
                    origin="repaired",
                    proposal_generation=proposal_generation,
                )
            elif next_validation == "bridge_check":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._schedule_check(
                        automatic=True,
                        proposal_generation=proposal_generation,
                    ),
                )
            elif next_validation == "bridge_validation":
                self._queue_auto_bridge_validation(
                    origin=(
                        "semantic_repair"
                        if automatic and automatic_source == "local_semantic_validation"
                        else "intent_repair"
                        if automatic and automatic_source == "intent_review"
                        else "manual_repair"
                    ),
                    proposal_generation=proposal_generation,
                )
            reply.deleteLater()

    def _start_stage_bridge_repair(
        self,
        *,
        stage_id: str,
        diagnostics: list[Any],
        proposal_generation: int,
    ) -> None:
        """Repair the earliest failing accepted fragment, never the full PATCH."""
        staged = self._staged_generation
        if (
            proposal_generation != self._proposal_generation
            or staged is None
            or not staged.complete
            or self._operation_in_progress()
            or not self._check_lifecycle.can_auto_stage_bridge_repair
        ):
            return
        try:
            generated_context = self._check_lifecycle.generated_context
            original_context = self._check_lifecycle.original_context
            original_request = self._check_lifecycle.original_request
            original_requirements = self._check_lifecycle.original_requirements
            original_hda_environment = self._check_lifecycle.original_hda_environment
            if (
                generated_context is None
                or original_context is None
                or original_request is None
                or original_requirements is None
            ):
                raise RuntimeError("The staged proposal no longer has complete frozen inputs.")
            if original_requirements.create_hda and original_hda_environment is None:
                raise RuntimeError("The Create HDA proposal has no trusted extension metadata.")
            if not self._guard_generated_context(generated_context):
                return
            repair_context = staged.bridge_repair_context(stage_id)
            affected_type_names = affected_planned_sop_type_names(
                staged.accepted_operations,
                (
                    diagnostic.operation_index
                    for diagnostic in diagnostics
                    if diagnostic.operation_index is not None
                ),
            )
            try:
                installed_capabilities = self._houdini_capability_discovery.discover_many(
                    affected_type_names
                )
            except Exception as error:
                raise RuntimeError(
                    "Installed Houdini SOP metadata inspection failed: %s" % error
                ) from error
            if affected_type_names and len(installed_capabilities) != len(affected_type_names):
                raise RuntimeError(
                    "Installed Houdini metadata could not be collected for every affected SOP type."
                )
            staged.record_houdini_capability_grounding(
                [capability_summary(item) for item in installed_capabilities]
            )
            attempt = staged.begin_stage_bridge_repair(stage_id)
            self._check_lifecycle.begin_auto_stage_bridge_repair(
                stage_title=repair_context.stage.title,
                stage_attempt=attempt,
                stage_limit=MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS,
            )
            payload = json.dumps(
                {
                    "context": original_context,
                    "request": original_request,
                    "requirements": original_requirements.to_dict(),
                    "hda_environment": (
                        original_hda_environment.to_dict()
                        if original_hda_environment is not None
                        else None
                    ),
                    "plan": staged.plan.to_dict(),
                    "stage": {
                        "id": repair_context.stage.id,
                        "title": repair_context.stage.title,
                        "goal": repair_context.stage.goal,
                        "role": repair_context.stage.role,
                    },
                    "previous_operations": repair_context.previous_operations,
                    "hda_asset_ref": staged.hda_asset_ref,
                    "stage_operations": repair_context.stage_operations,
                    "later_operations": repair_context.later_operations,
                    "later_stages": [
                        {
                            "id": stage.id,
                            "title": stage.title,
                            "goal": stage.goal,
                            "role": stage.role,
                        }
                        for stage in repair_context.later_stages
                    ],
                    "exported_ids": repair_context.exported_ids,
                    "later_consumed_refs": repair_context.later_consumed_refs,
                    **(
                        {
                            "houdini_capabilities": {
                                "node_types": [
                                    capability.to_dict()
                                    for capability in installed_capabilities
                                ]
                            }
                        }
                        if installed_capabilities
                        else {}
                    ),
                    "errors": [
                        {
                            "operation_index": diagnostic.operation_index,
                            "message": diagnostic.message,
                            **(
                                {"action": diagnostic.action}
                                if diagnostic.action is not None
                                else {}
                            ),
                        }
                        for diagnostic in diagnostics
                        if diagnostic.operation_index is not None
                    ],
                }
            ).encode("utf-8")
            proposal_revision = self._check_lifecycle.proposal_revision
        except (RuntimeError, ValueError) as error:
            self._check_lifecycle.finish_auto_preparation_failure(
                "Automatic Stage Bridge Repair could not start: %s" % error
            )
            self._render_check_lifecycle()
            return

        request = QtNetwork.QNetworkRequest(
            QtCore.QUrl("%s/repair-stage-bridge" % LOCAL_AGENT_URL)
        )
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._repair_reply = reply
        self._set_repair_busy(
            True,
            "Repairing %s — %d/%d"
            % (
                repair_context.stage.title,
                attempt,
                MAX_STAGE_BRIDGE_REPAIR_ATTEMPTS,
            ),
        )
        reply.finished.connect(
            lambda: self._handle_stage_bridge_repair_reply(
                reply,
                stage_id=stage_id,
                stage_title=repair_context.stage.title,
                diagnostics=diagnostics,
                proposal_generation=proposal_generation,
                proposal_revision=proposal_revision,
            )
        )

    def _handle_stage_bridge_repair_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        *,
        stage_id: str,
        stage_title: str,
        diagnostics: list[Any],
        proposal_generation: int,
        proposal_revision: int,
    ) -> None:
        """Install one validated fragment, rebuild PATCH, then re-run Check."""
        next_action: str | None = None
        try:
            staged = self._staged_generation
            if (
                proposal_generation != self._proposal_generation
                or staged is None
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
                return
            status = _http_status(reply)
            if status != 200:
                message = _operation_error_message(
                    "Stage Bridge Repair", status, _reply_text(reply), reply.errorString()
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Automatic Stage Bridge Repair request failed.\n%s" % message
                )
                return
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None or not self._guard_generated_context(generated_context):
                return
            display = build_stage_generation_display(_json_reply(reply))
            if display.stage_id != stage_id:
                raise ValueError("Stage Bridge Repair response does not match the selected stage.")
            replaced = staged.replace_accepted_fragment(
                stage_id=stage_id,
                operations=display.operations,
                semantic_errors=display.semantic_errors,
            )
            if not replaced:
                self._set_local_validation(
                    "STAGE BRIDGE REPAIR\n%s\n\nLOCAL SEMANTIC VALIDATION\n✗ %s"
                    % (stage_title, "\n✗ ".join(display.semantic_errors))
                )
                if (
                    staged.can_repair_bridge_stage(stage_id)
                    and self._check_lifecycle.can_auto_stage_bridge_repair
                ):
                    next_action = "retry"
                else:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        'Stage "%s" could not produce a locally valid replacement fragment.'
                        % stage_title
                    )
                return

            assembled_patch = list(staged.accepted_operations)
            self.patch_output.setPlainText(
                json.dumps(assembled_patch, indent=2, sort_keys=True, ensure_ascii=False)
            )
            self._set_local_validation(
                "STAGE BRIDGE REPAIR\n✓ %s replaced\n✓ Cumulative Local Semantic Validation passed"
                % stage_title
            )
            self._check_lifecycle.record_repaired_patch(
                assembled_patch,
                semantic_errors=[],
            )
            self._check_lifecycle.record_auto_stage_bridge_repair_success(stage_title)
            next_action = "check"
        except (ValueError, json.JSONDecodeError) as error:
            message = "Stage Bridge Repair failed.\nCould not display the replacement fragment: %s" % error
            self._set_local_validation(message)
            self._check_lifecycle.finish_auto_preparation_failure(message)
        finally:
            self._repair_reply = None
            self._check_lifecycle.finish_repair_request()
            self._set_repair_busy(False)
            self._render_check_lifecycle()
            if next_action == "retry":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_stage_bridge_repair(
                        stage_id=stage_id,
                        diagnostics=diagnostics,
                        proposal_generation=proposal_generation,
                    ),
                )
            elif next_action == "check":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._schedule_check(
                        automatic=True,
                        proposal_generation=proposal_generation,
                    ),
                )
            reply.deleteLater()

    def _queue_auto_semantic_repair(self, *, origin: str, proposal_generation: int) -> None:
        """Defer bounded local-semantic repair before any Houdini Bridge Check."""
        QtCore.QTimer.singleShot(
            0,
            lambda: self._start_auto_semantic_repair(
                origin=origin,
                proposal_generation=proposal_generation,
            ),
        )

    def _start_auto_semantic_repair(self, *, origin: str, proposal_generation: int) -> None:
        if proposal_generation != self._proposal_generation or self._operation_in_progress():
            return
        try:
            self._check_lifecycle.start_auto_semantic_repair(origin=origin)
            if not self._check_lifecycle.can_auto_semantic_repair:
                self._check_lifecycle.finish_auto_preparation_failure(
                    self._check_lifecycle.auto_repair_limit_detail(
                        "local_semantic_validation"
                    )
                )
                self._render_check_lifecycle()
                return
        except RuntimeError as error:
            self._set_local_validation(str(error))
            return
        self._render_check_lifecycle()
        QtCore.QTimer.singleShot(
            0,
            lambda: self._start_repair(
                automatic=True,
                proposal_generation=proposal_generation,
            ),
        )

    def _queue_auto_bridge_validation(self, *, origin: str, proposal_generation: int) -> None:
        """Defer automatic validation until the current Qt callback has finished."""
        QtCore.QTimer.singleShot(
            0,
            lambda: self._start_auto_bridge_validation(
                origin=origin,
                proposal_generation=proposal_generation,
            ),
        )

    def _start_auto_bridge_validation(self, *, origin: str, proposal_generation: int) -> None:
        if proposal_generation != self._proposal_generation or self._operation_in_progress():
            return
        try:
            self._check_lifecycle.start_auto_bridge_validation(origin=origin)
        except RuntimeError as error:
            self._set_local_validation(str(error))
            return
        self._render_check_lifecycle()
        self._schedule_check(
            automatic=True,
            proposal_generation=proposal_generation,
        )

    def _guard_generated_context(self, generated_context: GeneratedPatchContext) -> bool:
        """Reject callbacks whose proposal is no longer in the captured SOP network."""
        try:
            self._require_main_thread()
            resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=self._classic_current_context_inspector(),
                resolve_node=hou.node,
            )
        except HoudiniContextChangedError as error:
            self._check_lifecycle.invalidate_for_context_change(str(error))
            self._render_check_lifecycle()
            return False
        except Exception as error:
            message = "Could not confirm the current Houdini context: %s" % error
            self._check_lifecycle.invalidate_for_context_change(message)
            self._set_local_validation(message)
            self._render_check_lifecycle()
            return False
        return True

    def _review(
        self,
        *,
        automatic: bool = False,
        proposal_generation: int | None = None,
    ) -> None:
        """Review only the exact current PATCH after a real Bridge Check pass."""
        generation = self._proposal_generation if proposal_generation is None else proposal_generation
        if generation != self._proposal_generation or self._operation_in_progress():
            return
        if automatic:
            if not self._check_lifecycle.auto_validation_active:
                return
        elif self._action_in_progress():
            return
        if not self._check_lifecycle.can_review:
            return
        proposal_revision = self._check_lifecycle.proposal_revision
        try:
            self._require_main_thread()
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None:
                return
            resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=self._classic_current_context_inspector(),
                resolve_node=hou.node,
            )
            original_requirements = self._check_lifecycle.original_requirements
            if original_requirements is None:
                raise RuntimeError("The current proposal has no requirement selections.")
            original_model = self._check_lifecycle.original_model
            if original_model is None:
                raise RuntimeError("The current proposal has no frozen local model.")
            original_proposal_scope = self._check_lifecycle.original_proposal_scope
            if original_proposal_scope is None:
                raise RuntimeError("The current proposal has no frozen Houdini scope.")
            original_hda_environment = self._check_lifecycle.original_hda_environment
            if original_requirements.create_hda and original_hda_environment is None:
                raise RuntimeError(
                    "The current Create HDA proposal has no trusted Houdini extension metadata."
                )
            self._check_lifecycle.begin_review()
            payload = json.dumps(
                {
                    "context": self._check_lifecycle.original_context,
                    "request": self._check_lifecycle.original_request,
                    "requirements": original_requirements.to_dict(),
                    "model": original_model,
                    "proposal_scope": original_proposal_scope,
                    "hda_environment": (
                        original_hda_environment.to_dict()
                        if original_hda_environment is not None
                        else None
                    ),
                    "patch": self._check_lifecycle.patch,
                    "houdini_check_passed": True,
                }
            ).encode("utf-8")
        except HoudiniContextChangedError as error:
            self._check_lifecycle.invalidate_for_context_change(str(error))
            self._render_check_lifecycle()
            return
        except Exception as error:
            message = "Intent Review could not start: %s" % error
            self._set_local_validation(message)
            if automatic:
                self._check_lifecycle.finish_auto_preparation_failure(message)
                self._render_check_lifecycle()
            return

        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/review" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._review_reply = reply
        self._set_review_busy(True, "Reviewing checked PATCH against the original intent…")
        self.intent_review_output.setPlainText("Running Local Qwen intent review…")
        reply.finished.connect(
            lambda: self._handle_review_reply(
                reply,
                automatic=automatic,
                proposal_generation=generation,
                proposal_revision=proposal_revision,
            )
        )

    def _handle_review_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        *,
        automatic: bool,
        proposal_generation: int,
        proposal_revision: int,
    ) -> None:
        next_action: str | None = None
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
                return
            status = _http_status(reply)
            if status != 200:
                message = _operation_error_message(
                    "Intent Review", status, _reply_text(reply), reply.errorString()
                )
                self._set_local_validation(message)
                if status is None:
                    self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Intent Review request failed.\n%s" % message
                    )
                return

            display = build_intent_review_display(_json_reply(reply))
            self._check_lifecycle.record_intent_review_result(
                display.status_text,
                passed=display.passed,
                review_result=display.review_result,
            )
            if automatic:
                self._check_lifecycle.record_auto_intent_review_result(
                    display.review_result,
                    passed=display.passed,
                )
                if display.passed:
                    self._check_lifecycle.mark_auto_preparation_ready()
                elif self._check_lifecycle.can_auto_intent_repair:
                    next_action = "repair"
                else:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        self._check_lifecycle.auto_repair_limit_detail("intent_review")
                    )
        except (ValueError, json.JSONDecodeError) as error:
            message = "Intent Review failed.\nCould not display the Intent Review: %s" % error
            self._set_local_validation(message)
            if automatic:
                self._check_lifecycle.finish_auto_preparation_failure(message)
        finally:
            self._review_reply = None
            self._check_lifecycle.finish_review_request()
            self._set_review_busy(False)
            self._render_check_lifecycle()
            if next_action == "repair":
                QtCore.QTimer.singleShot(
                    0,
                    lambda: self._start_repair(
                        automatic=True,
                        proposal_generation=proposal_generation,
                    ),
                )
            reply.deleteLater()

    def _set_generate_busy(self, busy: bool, message: str | None = None) -> None:
        self.generate_button.setText("Generating…" if busy else "Generate")
        if busy:
            self._set_service_busy()
        else:
            self._restore_service_indicator()
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_check_busy(self, busy: bool) -> None:
        self.check_button.setText("Checking…" if busy else "Check")
        if busy:
            self._set_service_busy()
        else:
            self._restore_service_indicator()
        self._sync_action_buttons()

    def _set_repair_busy(self, busy: bool, message: str | None = None) -> None:
        self.repair_button.setText("Repairing…" if busy else "Repair")
        if busy:
            self._set_service_busy()
        else:
            self._restore_service_indicator()
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_review_busy(self, busy: bool, message: str | None = None) -> None:
        self.review_button.setText("Reviewing…" if busy else "Review")
        if busy:
            self._set_service_busy()
        else:
            self._restore_service_indicator()
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_execute_busy(self, busy: bool) -> None:
        self.execute_button.setText("Executing…" if busy else "Execute")
        if busy:
            self._set_service_busy()
        else:
            self._restore_service_indicator()
        self._sync_action_buttons()

    def _render_check_lifecycle(self) -> None:
        self._sync_action_buttons()
        self.proposal_status_output.setText(self._check_lifecycle.main_status_text)
        self.houdini_check_output.setPlainText(self._check_lifecycle.houdini_check_text)
        self.houdini_validation_output.setPlainText(self._check_lifecycle.auto_validation_text)
        self.intent_review_output.setPlainText(self._check_lifecycle.intent_review_text)
        self.execution_output.setPlainText(self._check_lifecycle.execution_text)
        repair_source = self._check_lifecycle.repair_source or "none"
        self.diagnostics_summary.setText(
            "Repair source: %s\nAutomatic repairs: %d/%d total; "
            "Semantic %d/%d; Full PATCH Bridge %d/%d; Stage Bridge %d; Intent %d/%d for this generation.\n"
            "Manual repairs: %d/%d."
            % (
                repair_source,
                self._check_lifecycle.auto_repair_operations,
                MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION,
                self._check_lifecycle.auto_semantic_repair_attempts,
                MAX_AUTO_SEMANTIC_REPAIR_ATTEMPTS,
                self._check_lifecycle.auto_bridge_repair_attempts,
                MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
                self._check_lifecycle.auto_stage_bridge_repairs,
                self._check_lifecycle.auto_intent_repair_attempts,
                MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
                self._check_lifecycle.repair_attempts,
                MAX_MANUAL_REPAIR_ATTEMPTS,
            )
            + (
                "\nInstalled Houdini grounding:\n"
                + "\n".join(
                    "- %s" % summary
                    for summary in self._check_lifecycle.houdini_capability_summaries
                )
                if self._check_lifecycle.houdini_capability_summaries
                else ""
            )
            + (
                "\nSemantic repair repeated the same validation errors."
                if self._check_lifecycle.semantic_repair_repeated
                else ""
            )
            + self._staged_generation_diagnostics()
        )

    def _staged_generation_diagnostics(self) -> str:
        staged = self._staged_generation
        if staged is None:
            return ""
        plan_lines = ["", "Plan:"]
        plan_lines.extend(
            "%d. %s%s"
            % (
                index + 1,
                stage.title,
                " — %s" % stage.role if stage.role != "general" else "",
            )
            for index, stage in enumerate(staged.stages)
        )
        if staged.hda_asset_ref is not None:
            plan_lines.append("HDA asset ref: %s" % staged.hda_asset_ref)
        if staged.events:
            plan_lines.extend(["", *staged.events])
        return "\n".join(plan_lines)

    def _action_in_progress(self) -> bool:
        return self._operation_in_progress() or self._check_lifecycle.auto_validation_active

    def _operation_in_progress(self) -> bool:
        return (
            self._generate_reply is not None
            or self._repair_reply is not None
            or self._review_reply is not None
            or self._check_in_progress
            or self._check_lifecycle.execution_in_progress
        )

    def _sync_action_buttons(self) -> None:
        busy = self._action_in_progress()
        self.generate_button.setEnabled(
            not busy and self._service_available and self._selected_model is not None
        )
        self.check_button.setEnabled(not busy and self._check_lifecycle.can_check)
        self.repair_button.setEnabled(not busy and self._check_lifecycle.can_repair)
        self.review_button.setEnabled(not busy and self._check_lifecycle.can_review)
        self.execute_button.setEnabled(not busy and self._check_lifecycle.can_execute)

    @staticmethod
    def _classic_current_context_inspector():
        try:
            from houdini_chat_bridge.context import inspect_current_context
        except ImportError as error:
            raise RuntimeError(
                "Classic Houdini Chat Bridge context export is unavailable. "
                "Install its development package before checking, repairing, or reviewing."
            ) from error
        return inspect_current_context

    def _set_local_validation(self, message: str) -> None:
        self.local_validation_output.setPlainText(message)

    @staticmethod
    def _require_main_thread() -> None:
        application = QtWidgets.QApplication.instance()
        if application is None or QtCore.QThread.currentThread() != application.thread():
            raise RuntimeError("Houdini context inspection must run on the main Qt thread.")


def _json_reply(reply: QtNetwork.QNetworkReply) -> Any:
    return json.loads(_reply_text(reply))


def _reply_text(reply: QtNetwork.QNetworkReply) -> str:
    return bytes(reply.readAll()).decode("utf-8", errors="replace")


def _http_status(reply: QtNetwork.QNetworkReply) -> int | None:
    value = reply.attribute(QtNetwork.QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    return value if isinstance(value, int) else None


def _http_error_message(status: int | None, response_text: str) -> str:
    detail = _structured_error_detail(response_text)
    status_text = str(status) if status is not None else "unknown"
    return "Local Agent request failed (HTTP %s): %s" % (status_text, detail)


def _operation_error_message(
    operation: str,
    status: int | None,
    response_text: str,
    transport_detail: str,
) -> str:
    """Keep endpoint failures distinct from proof that the service is unreachable."""
    if status is not None:
        return "%s failed.\n%s" % (operation, _http_error_message(status, response_text))
    return "%s failed.\n%s\n%s" % (
        operation,
        service_unavailable_message(),
        transport_detail or "No HTTP response was received.",
    )


def _structured_error_detail(response_text: str) -> str:
    """Extract the safe server error model rather than rendering raw JSON."""
    fallback = response_text.strip() or "No response body."
    try:
        payload = json.loads(response_text)
    except (TypeError, json.JSONDecodeError):
        return fallback
    if not isinstance(payload, dict):
        return fallback
    detail = payload.get("detail")
    if isinstance(detail, dict):
        error = detail.get("error")
        message = detail.get("message")
        if isinstance(error, str) and isinstance(message, str):
            return "%s: %s" % (error, message)
        if isinstance(message, str):
            return message
    if isinstance(detail, str):
        return detail
    return fallback


def _is_invalid_hda_stage_plan_error(response_text: str) -> bool:
    """Recognize the service's safe bounded-planning lifecycle error."""
    try:
        payload = json.loads(response_text)
    except (TypeError, json.JSONDecodeError):
        return False
    detail = payload.get("detail") if isinstance(payload, dict) else None
    return isinstance(detail, dict) and detail.get("error") == "invalid_hda_stage_plan"


def _is_output_truncated_error(response_text: str) -> bool:
    """Recognize only the service's safe length category, never raw model text."""
    try:
        payload = json.loads(response_text)
    except (TypeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    detail = payload.get("detail")
    return isinstance(detail, dict) and detail.get("error") == "ollama_output_truncated"
