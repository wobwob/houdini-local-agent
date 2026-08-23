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
    resolve_guarded_execution_root,
    run_bridge_check,
    run_manual_execute,
)
from .check_state import (
    MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
    MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
    MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION,
    MAX_MANUAL_REPAIR_ATTEMPTS,
    CheckLifecycle,
)
from .context_export import export_selected_upstream_context
from .presentation import (
    LOCAL_AGENT_URL,
    build_execution_display,
    build_generation_display,
    build_houdini_check_display,
    build_intent_review_display,
    format_service_indicator,
    service_unavailable_message,
)
from .service_manager import ServiceStatus, get_local_agent_service_manager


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
        self._repair_reply: QtNetwork.QNetworkReply | None = None
        self._review_reply: QtNetwork.QNetworkReply | None = None
        self._check_in_progress = False
        self._proposal_generation = 0
        self._check_lifecycle = CheckLifecycle()
        self._service_model: str | None = None
        self._service_available = False
        self._service_state = "unknown"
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

        title = QtWidgets.QLabel("Houdini Local Agent [EXPERIMENTAL]")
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
        service_layout.addWidget(self.start_service_button)
        self.stop_service_button = QtWidgets.QPushButton("Stop Service")
        self.stop_service_button.setAutoDefault(False)
        self.stop_service_button.setVisible(False)
        self.stop_service_button.setEnabled(False)
        service_layout.addWidget(self.stop_service_button)
        layout.addLayout(service_layout)
        self._set_service_indicator("unknown", "Checking Local Agent…")

        context_group = QtWidgets.QGroupBox("Context")
        context_layout = QtWidgets.QFormLayout(context_group)
        self.context_mode = QtWidgets.QComboBox()
        self.context_mode.addItem("Selected + Upstream")
        self.context_mode.setToolTip(
            "Exports the first selected node and its wired upstream dependencies."
        )
        context_layout.addRow("Mode", self.context_mode)
        layout.addWidget(context_group)

        request_group = QtWidgets.QGroupBox("Request")
        request_layout = QtWidgets.QVBoxLayout(request_group)
        self.request_editor = QtWidgets.QPlainTextEdit()
        self.request_editor.setPlaceholderText("Add a Transform after this node…")
        self.request_editor.setMinimumHeight(110)
        request_layout.addWidget(self.request_editor)
        request_buttons = QtWidgets.QHBoxLayout()
        request_buttons.addStretch(1)
        self.generate_button = QtWidgets.QPushButton("Generate")
        self.generate_button.setDefault(True)
        request_buttons.addWidget(self.generate_button)
        request_layout.addLayout(request_buttons)
        layout.addWidget(request_group)

        self.patch_group = QtWidgets.QGroupBox("Proposal")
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

        self.diagnostics_toggle = QtWidgets.QToolButton()
        self.diagnostics_toggle.setText("Diagnostics")
        self.diagnostics_toggle.setCheckable(True)
        self.diagnostics_toggle.setChecked(False)
        self.diagnostics_toggle.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        self.diagnostics_toggle.setToolButtonStyle(
            QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon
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
        manual_controls.addWidget(self.check_button)
        self.repair_button = QtWidgets.QPushButton("Repair")
        self.repair_button.setEnabled(False)
        manual_controls.addWidget(self.repair_button)
        self.review_button = QtWidgets.QPushButton("Review")
        self.review_button.setEnabled(False)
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

    def _toggle_diagnostics(self, expanded: bool) -> None:
        self.diagnostics_content.setVisible(expanded)
        self.diagnostics_toggle.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow
        )

    def _set_service_indicator(self, state: str, message: str) -> None:
        self.agent_status_label.setText(format_service_indicator(state, message))

    def _set_service_ready(self, model: str) -> None:
        self._service_available = True
        self._service_model = model
        self._service_state = "ready"
        self._set_service_indicator("ready", "Local Agent ready — %s" % model)

    def _set_service_unavailable(self) -> None:
        self._service_manager.report_service_unavailable(service_unavailable_message())

    def _set_service_busy(self) -> None:
        model = " — %s" % self._service_model if self._service_model else ""
        self._set_service_indicator("busy", "Local Agent working%s" % model)

    def _restore_service_indicator(self) -> None:
        if self._service_state == "starting":
            self._set_service_indicator("busy", "Starting Local Agent…")
        elif self._service_state == "stopping":
            self._set_service_indicator("busy", "Stopping Local Agent…")
        elif self._service_state == "stopped":
            self._set_service_indicator("unknown", "Local Agent stopped")
        elif self._service_available and self._service_model:
            self._set_service_ready(self._service_model)
        elif self._service_state in {"unavailable", "conflict"}:
            self._set_service_indicator("unavailable", "Local Agent unavailable")
        else:
            self._set_service_indicator("unknown", "Checking Local Agent…")

    def _handle_service_status(self, status: ServiceStatus) -> None:
        """Render the one shared session service state without changing proposal state."""
        self._service_state = status.state
        self._service_model = status.model
        self._service_available = status.state == "ready"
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
        if not self._operation_in_progress():
            if status.state == "ready" and status.model:
                self._set_service_ready(status.model)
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
        request_text = self.request_editor.toPlainText().strip()
        if not request_text:
            self._set_local_validation("Enter a request before generating a Local Agent PATCH.")
            return

        self._proposal_generation += 1
        proposal_generation = self._proposal_generation
        self._check_lifecycle.begin_generation()
        self.patch_output.clear()
        self._set_local_validation("Waiting for structured Local Agent response…")
        self._render_check_lifecycle()

        try:
            self._require_main_thread()
            generated_context = self._capture_generated_patch_context()
            context = self._capture_selected_upstream_context()
        except Exception as error:
            self._set_local_validation(str(error))
            self._check_lifecycle.finish_auto_preparation_failure(
                str(error), allow_manual_repair=False
            )
            self._render_check_lifecycle()
            return

        payload = json.dumps({"context": context, "request": request_text}).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/generate" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._generate_reply = reply
        self._set_generate_busy(True, "Generating PATCH from the local Qwen model…")
        reply.finished.connect(
            lambda: self._handle_generate_reply(
                reply, generated_context, context, request_text, proposal_generation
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

    def _handle_generate_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        generated_context: GeneratedPatchContext,
        original_context: str,
        original_request: str,
        proposal_generation: int,
    ) -> None:
        try:
            if proposal_generation != self._proposal_generation:
                return
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_local_validation(
                    "%s\n%s" % (service_unavailable_message(), reply.errorString())
                )
                self._set_service_unavailable()
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Local Agent generation request failed.", allow_manual_repair=False
                )
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(_http_error_message(status, _reply_text(reply)))
                self._set_service_unavailable()
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Local Agent generation request failed.", allow_manual_repair=False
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
                original_request=original_request,
                semantic_errors=display.semantic_errors,
            )
            self._render_check_lifecycle()
            if display.has_semantic_errors:
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Generated PATCH failed local semantic validation; Bridge Check was not started.",
                    allow_manual_repair=False,
                )
                self._render_check_lifecycle()
                return
            self._queue_auto_bridge_validation(
                origin="generated",
                proposal_generation=proposal_generation,
            )
        except (ValueError, json.JSONDecodeError) as error:
            message = "Could not display the Local Agent response: %s" % error
            self._set_local_validation(message)
            self._set_service_unavailable()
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
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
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
            self._check_lifecycle.record_check_result(
                display.status_text, passed=display.passed
            )
            if automatic:
                self._check_lifecycle.record_auto_bridge_check_result(
                    display.status_text,
                    passed=display.passed,
                )
                if display.passed:
                    next_action = "review"
                else:
                    if self._check_lifecycle.can_auto_bridge_repair:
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

    def _repair(self) -> None:
        """Manually repair the current explicit diagnosis."""
        self._start_repair(
            automatic=False,
            proposal_generation=self._proposal_generation,
        )

    def _start_repair(self, *, automatic: bool, proposal_generation: int) -> None:
        if proposal_generation != self._proposal_generation or self._operation_in_progress():
            return
        if automatic:
            if not (
                self._check_lifecycle.can_auto_bridge_repair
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
            resolve_guarded_execution_root(
                generated_context,
                inspect_current_context=self._classic_current_context_inspector(),
                resolve_node=hou.node,
            )
            repair_feedback = self._check_lifecycle.repair_feedback
            if repair_feedback is None:
                return
            proposal_revision = self._check_lifecycle.proposal_revision
            if automatic:
                if repair_feedback.source == "bridge_check":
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
                    else "Repairing PATCH with Intent Review feedback…"
                )
            if repair_feedback.source == "bridge_check":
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
                    "patch": self._check_lifecycle.patch,
                    "feedback": feedback_payload,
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
        next_validation = False
        try:
            if (
                proposal_generation != self._proposal_generation
                or not self._check_lifecycle.is_current_proposal(proposal_revision)
            ):
                return
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_local_validation(
                    "Repair request failed.\n%s\n%s"
                    % (service_unavailable_message(), reply.errorString())
                )
                self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Repair request failed."
                    )
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(
                    "Repair request failed.\n%s" % _http_error_message(status, _reply_text(reply))
                )
                self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Repair request failed."
                    )
                return
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None or not self._guard_generated_context(generated_context):
                return

            display = build_generation_display(_json_reply(reply))
            self.patch_output.setPlainText(display.patch_text)
            self._set_local_validation(display.status_text)
            self._check_lifecycle.record_repaired_patch(
                display.patch,
                semantic_errors=display.semantic_errors,
            )
            if display.has_semantic_errors:
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "The repaired PATCH failed local semantic validation; Bridge Check was not run.",
                        allow_manual_repair=False,
                    )
                return
            if automatic:
                if automatic_source == "bridge_check":
                    self._check_lifecycle.record_auto_bridge_repair_success()
                else:
                    self._check_lifecycle.record_auto_intent_repair_success()
            next_validation = True
        except (ValueError, json.JSONDecodeError) as error:
            self._set_local_validation("Could not display the repaired PATCH: %s" % error)
            self._set_service_unavailable()
            if automatic:
                self._check_lifecycle.finish_auto_preparation_failure(
                    "Automatic Repair returned an invalid response."
                )
        finally:
            self._repair_reply = None
            self._check_lifecycle.finish_repair_request()
            self._set_repair_busy(False)
            self._render_check_lifecycle()
            if next_validation:
                if automatic and automatic_source == "bridge_check":
                    QtCore.QTimer.singleShot(
                        0,
                        lambda: self._schedule_check(
                            automatic=True,
                            proposal_generation=proposal_generation,
                        ),
                    )
                elif automatic and automatic_source == "intent_review":
                    self._queue_auto_bridge_validation(
                        origin="intent_repair",
                        proposal_generation=proposal_generation,
                    )
                else:
                    self._queue_auto_bridge_validation(
                        origin="manual_repair",
                        proposal_generation=proposal_generation,
                    )
            reply.deleteLater()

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
            self._check_lifecycle.begin_review()
            payload = json.dumps(
                {
                    "context": self._check_lifecycle.original_context,
                    "request": self._check_lifecycle.original_request,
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
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_local_validation(
                    "Intent Review request failed.\n%s\n%s"
                    % (service_unavailable_message(), reply.errorString())
                )
                self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Intent Review request failed."
                    )
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(
                    "Intent Review request failed.\n%s"
                    % _http_error_message(status, _reply_text(reply))
                )
                self._set_service_unavailable()
                if automatic:
                    self._check_lifecycle.finish_auto_preparation_failure(
                        "Automatic Intent Review request failed."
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
            message = "Could not display the Intent Review: %s" % error
            self._set_local_validation(message)
            self._set_service_unavailable()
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
            "Bridge %d/%d for current PATCH; Intent %d/%d for this generation.\n"
            "Manual repairs: %d/%d."
            % (
                repair_source,
                self._check_lifecycle.auto_repair_operations,
                MAX_AUTO_REPAIR_OPERATIONS_PER_GENERATION,
                self._check_lifecycle.auto_bridge_repair_attempts,
                MAX_AUTO_BRIDGE_REPAIR_ATTEMPTS,
                self._check_lifecycle.auto_intent_repair_attempts,
                MAX_AUTO_INTENT_REPAIR_ATTEMPTS,
                self._check_lifecycle.repair_attempts,
                MAX_MANUAL_REPAIR_ATTEMPTS,
            )
        )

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
        self.generate_button.setEnabled(not busy and self._service_available)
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
    detail = response_text.strip() or "No response body."
    status_text = str(status) if status is not None else "unknown"
    return "Local Agent request failed (HTTP %s): %s" % (status_text, detail)
