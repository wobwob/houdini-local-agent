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
from .check_state import CheckLifecycle
from .context_export import export_selected_upstream_context
from .presentation import (
    LOCAL_AGENT_URL,
    build_execution_display,
    build_generation_display,
    build_houdini_check_display,
    build_intent_review_display,
    format_health_status,
    service_unavailable_message,
)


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
        self._health_reply: QtNetwork.QNetworkReply | None = None
        self._generate_reply: QtNetwork.QNetworkReply | None = None
        self._repair_reply: QtNetwork.QNetworkReply | None = None
        self._review_reply: QtNetwork.QNetworkReply | None = None
        self._check_in_progress = False
        self._proposal_generation = 0
        self._check_lifecycle = CheckLifecycle()
        self._build_ui()
        self._check_health()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        title = QtWidgets.QLabel("Houdini Local Agent [EXPERIMENTAL]")
        title.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.TitleFont))
        layout.addWidget(title)

        self.agent_status_label = QtWidgets.QLabel("● Checking Local Agent…")
        self.agent_status_label.setWordWrap(True)
        layout.addWidget(self.agent_status_label)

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

        self.patch_group = QtWidgets.QGroupBox("Generated PATCH")
        patch_layout = QtWidgets.QVBoxLayout(self.patch_group)
        self.patch_output = QtWidgets.QPlainTextEdit()
        self.patch_output.setReadOnly(True)
        self.patch_output.setMinimumHeight(240)
        self.patch_output.setPlaceholderText("Generated PATCH JSON appears here for validation and review.")
        self.patch_output.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.patch_output.setFont(
            QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        )
        patch_layout.addWidget(self.patch_output)
        layout.addWidget(self.patch_group, 1)

        validation_group = QtWidgets.QGroupBox("Local Validation")
        validation_layout = QtWidgets.QVBoxLayout(validation_group)
        self.local_validation_output = QtWidgets.QPlainTextEdit()
        self.local_validation_output.setReadOnly(True)
        self.local_validation_output.setMinimumHeight(120)
        self.local_validation_output.setPlainText("Waiting for generated PATCH.")
        validation_layout.addWidget(self.local_validation_output)
        check_buttons = QtWidgets.QHBoxLayout()
        check_buttons.addStretch(1)
        self.check_button = QtWidgets.QPushButton("Check")
        self.check_button.setEnabled(False)
        check_buttons.addWidget(self.check_button)
        self.repair_button = QtWidgets.QPushButton("Repair")
        self.repair_button.setEnabled(False)
        check_buttons.addWidget(self.repair_button)
        self.review_button = QtWidgets.QPushButton("Review")
        self.review_button.setEnabled(False)
        check_buttons.addWidget(self.review_button)
        self.execute_button = QtWidgets.QPushButton("Execute")
        self.execute_button.setEnabled(False)
        self.execute_button.setAutoDefault(False)
        self.execute_button.setToolTip(
            "Run a final Classic Bridge preflight, then execute this reviewed PATCH once."
        )
        check_buttons.addWidget(self.execute_button)
        validation_layout.addLayout(check_buttons)
        layout.addWidget(validation_group)

        check_group = QtWidgets.QGroupBox("Houdini Check")
        check_layout = QtWidgets.QVBoxLayout(check_group)
        self.houdini_check_output = QtWidgets.QPlainTextEdit()
        self.houdini_check_output.setReadOnly(True)
        self.houdini_check_output.setMinimumHeight(120)
        self.houdini_check_output.setPlainText(self._check_lifecycle.houdini_check_text)
        check_layout.addWidget(self.houdini_check_output)
        layout.addWidget(check_group)

        validation_progress_group = QtWidgets.QGroupBox("Houdini Validation")
        validation_progress_layout = QtWidgets.QVBoxLayout(validation_progress_group)
        self.houdini_validation_output = QtWidgets.QPlainTextEdit()
        self.houdini_validation_output.setReadOnly(True)
        self.houdini_validation_output.setMinimumHeight(150)
        self.houdini_validation_output.setPlainText(self._check_lifecycle.auto_validation_text)
        validation_progress_layout.addWidget(self.houdini_validation_output)
        layout.addWidget(validation_progress_group)

        review_group = QtWidgets.QGroupBox("Intent Review")
        review_layout = QtWidgets.QVBoxLayout(review_group)
        self.intent_review_output = QtWidgets.QPlainTextEdit()
        self.intent_review_output.setReadOnly(True)
        self.intent_review_output.setMinimumHeight(120)
        self.intent_review_output.setPlainText(self._check_lifecycle.intent_review_text)
        review_layout.addWidget(self.intent_review_output)
        layout.addWidget(review_group)

        execution_group = QtWidgets.QGroupBox("Execution")
        execution_layout = QtWidgets.QVBoxLayout(execution_group)
        self.execution_output = QtWidgets.QPlainTextEdit()
        self.execution_output.setReadOnly(True)
        self.execution_output.setMinimumHeight(100)
        self.execution_output.setPlainText(self._check_lifecycle.execution_text)
        execution_layout.addWidget(self.execution_output)
        layout.addWidget(execution_group)

        self.generate_button.clicked.connect(self._generate)
        self.check_button.clicked.connect(self._schedule_check)
        self.repair_button.clicked.connect(self._repair)
        self.review_button.clicked.connect(self._review)
        self.execute_button.clicked.connect(self._schedule_execute)

    def _check_health(self) -> None:
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/health" % LOCAL_AGENT_URL))
        reply = self._network_manager.get(request)
        self._health_reply = reply
        reply.finished.connect(lambda: self._handle_health_reply(reply))

    def _handle_health_reply(self, reply: QtNetwork.QNetworkReply) -> None:
        try:
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self.agent_status_label.setText("○ Local Agent unavailable")
                return
            if _http_status(reply) != 200:
                self.agent_status_label.setText("○ Local Agent unavailable")
                return
            self.agent_status_label.setText(format_health_status(_json_reply(reply)))
        except (ValueError, json.JSONDecodeError):
            self.agent_status_label.setText("○ Local Agent unavailable")
        finally:
            self._health_reply = None
            reply.deleteLater()

    def _generate(self) -> None:
        if self._action_in_progress():
            return
        request_text = self.request_editor.toPlainText().strip()
        if not request_text:
            self._set_local_validation("Enter a request before generating a Local Agent PATCH.")
            return

        self._proposal_generation += 1
        proposal_generation = self._proposal_generation
        self._check_lifecycle.begin_generation()
        self.patch_group.setTitle("Generated PATCH")
        self.patch_output.clear()
        self._set_local_validation("Waiting for structured Local Agent response…")
        self._render_check_lifecycle()

        try:
            self._require_main_thread()
            generated_context = self._capture_generated_patch_context()
            context = self._capture_selected_upstream_context()
        except Exception as error:
            self._set_local_validation(str(error))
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
                self.agent_status_label.setText("○ Local Agent unavailable")
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(_http_error_message(status, _reply_text(reply)))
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
                self._check_lifecycle.auto_validation_text = (
                    "HOUDINI VALIDATION\n\n✗ Generated PATCH failed local semantic validation. "
                    "Bridge Check was not started."
                )
                self._render_check_lifecycle()
                return
            self._queue_auto_bridge_validation(
                origin="generated",
                proposal_generation=proposal_generation,
            )
        except (ValueError, json.JSONDecodeError) as error:
            self._set_local_validation("Could not display the Local Agent response: %s" % error)
        finally:
            self._generate_reply = None
            self._set_generate_busy(False)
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
        self._check_lifecycle.begin_check()
        self._check_in_progress = True
        self._set_check_busy(True)
        self.houdini_check_output.setPlainText("Running Classic Bridge preflight…")
        QtCore.QTimer.singleShot(
            0,
            lambda: self._run_check(
                automatic=automatic,
                proposal_generation=generation,
            ),
        )

    def _run_check(self, *, automatic: bool, proposal_generation: int) -> None:
        next_action: str | None = None
        try:
            if proposal_generation != self._proposal_generation:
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
                if not display.passed:
                    if self._check_lifecycle.can_auto_bridge_repair:
                        next_action = "repair"
                    else:
                        self._check_lifecycle.finish_auto_bridge_validation_failure()
        except HoudiniContextChangedError as error:
            self._check_lifecycle.invalidate_for_context_change(str(error))
        except Exception as error:
            error_text = "✗ Houdini Check could not run\n\n%s" % error
            self._check_lifecycle.record_check_result(error_text, passed=False)
            if automatic:
                self._check_lifecycle.record_auto_bridge_check_result(error_text, passed=False)
                self._check_lifecycle.finish_auto_bridge_validation_failure(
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
            if not self._check_lifecycle.can_auto_bridge_repair:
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
            if automatic:
                if repair_feedback.source != "bridge_check":
                    return
                attempt = self._check_lifecycle.begin_auto_bridge_repair()
                busy_message = "Running automatic Bridge Repair %d…" % attempt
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
                self._check_lifecycle.finish_auto_bridge_validation_failure(
                    "Automatic Bridge Repair could not start: %s" % error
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
                proposal_generation=proposal_generation,
            )
        )

    def _handle_repair_reply(
        self,
        reply: QtNetwork.QNetworkReply,
        attempt: int,
        *,
        automatic: bool,
        proposal_generation: int,
    ) -> None:
        next_validation = False
        try:
            if proposal_generation != self._proposal_generation:
                return
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_local_validation(
                    "Repair request failed.\n%s\n%s"
                    % (service_unavailable_message(), reply.errorString())
                )
                self.agent_status_label.setText("○ Local Agent unavailable")
                if automatic:
                    self._check_lifecycle.finish_auto_bridge_validation_failure(
                        "Automatic Bridge Repair request failed."
                    )
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(
                    "Repair request failed.\n%s" % _http_error_message(status, _reply_text(reply))
                )
                if automatic:
                    self._check_lifecycle.finish_auto_bridge_validation_failure(
                        "Automatic Bridge Repair request failed."
                    )
                return
            generated_context = self._check_lifecycle.generated_context
            if generated_context is None or not self._guard_generated_context(generated_context):
                return

            display = build_generation_display(_json_reply(reply))
            self.patch_output.setPlainText(display.patch_text)
            label = "Automatic Bridge Repair" if automatic else "Repaired PATCH"
            self.patch_group.setTitle("%s — attempt %d" % (label, attempt))
            self._set_local_validation(display.status_text)
            self._check_lifecycle.record_repaired_patch(
                display.patch,
                semantic_errors=display.semantic_errors,
            )
            if display.has_semantic_errors:
                if automatic:
                    self._check_lifecycle.finish_auto_bridge_validation_failure(
                        "The repaired PATCH failed local semantic validation; Bridge Check was not run.",
                        allow_manual_repair=False,
                    )
                return
            if automatic:
                self._check_lifecycle.record_auto_bridge_repair_success()
            next_validation = True
        except (ValueError, json.JSONDecodeError) as error:
            self._set_local_validation("Could not display the repaired PATCH: %s" % error)
            if automatic:
                self._check_lifecycle.finish_auto_bridge_validation_failure(
                    "Automatic Bridge Repair returned an invalid response."
                )
        finally:
            self._repair_reply = None
            self._check_lifecycle.finish_repair_request()
            self._set_repair_busy(False)
            self._render_check_lifecycle()
            if next_validation:
                if automatic:
                    QtCore.QTimer.singleShot(
                        0,
                        lambda: self._schedule_check(
                            automatic=True,
                            proposal_generation=proposal_generation,
                        ),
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

    def _review(self) -> None:
        """Request a manual diagnosis of the exact Bridge-checked PATCH."""
        if self._action_in_progress() or not self._check_lifecycle.can_review:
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
            self._set_local_validation("Intent Review could not start: %s" % error)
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
        reply.finished.connect(lambda: self._handle_review_reply(reply))

    def _handle_review_reply(self, reply: QtNetwork.QNetworkReply) -> None:
        try:
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_local_validation(
                    "Intent Review request failed.\n%s\n%s"
                    % (service_unavailable_message(), reply.errorString())
                )
                self.agent_status_label.setText("○ Local Agent unavailable")
                return
            status = _http_status(reply)
            if status != 200:
                self._set_local_validation(
                    "Intent Review request failed.\n%s"
                    % _http_error_message(status, _reply_text(reply))
                )
                return

            display = build_intent_review_display(_json_reply(reply))
            self._check_lifecycle.record_intent_review_result(
                display.status_text,
                passed=display.passed,
                review_result=display.review_result,
            )
        except (ValueError, json.JSONDecodeError) as error:
            self._set_local_validation("Could not display the Intent Review: %s" % error)
        finally:
            self._review_reply = None
            self._check_lifecycle.finish_review_request()
            self._set_review_busy(False)
            self._render_check_lifecycle()
            reply.deleteLater()

    def _set_generate_busy(self, busy: bool, message: str | None = None) -> None:
        self.generate_button.setText("Generating…" if busy else "Generate")
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_check_busy(self, busy: bool) -> None:
        self.check_button.setText("Checking…" if busy else "Check")
        self._sync_action_buttons()

    def _set_repair_busy(self, busy: bool, message: str | None = None) -> None:
        self.repair_button.setText("Repairing…" if busy else "Repair")
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_review_busy(self, busy: bool, message: str | None = None) -> None:
        self.review_button.setText("Reviewing…" if busy else "Review")
        self._sync_action_buttons()
        if message is not None:
            self._set_local_validation(message)

    def _set_execute_busy(self, busy: bool) -> None:
        self.execute_button.setText("Executing…" if busy else "Execute")
        self._sync_action_buttons()

    def _render_check_lifecycle(self) -> None:
        self._sync_action_buttons()
        self.houdini_check_output.setPlainText(self._check_lifecycle.houdini_check_text)
        self.houdini_validation_output.setPlainText(self._check_lifecycle.auto_validation_text)
        self.intent_review_output.setPlainText(self._check_lifecycle.intent_review_text)
        self.execution_output.setPlainText(self._check_lifecycle.execution_text)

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
        self.generate_button.setEnabled(not busy)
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
