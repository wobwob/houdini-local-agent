"""Read-only experimental Houdini Python Panel for the Local Agent service."""

from __future__ import annotations

import json
from typing import Any

import hou
from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from .context_export import export_selected_upstream_context
from .presentation import (
    LOCAL_AGENT_URL,
    build_generation_display,
    format_health_status,
    service_unavailable_message,
)


def create_panel() -> QtWidgets.QWidget:
    """Create the Python Panel root widget on Houdini's main Qt thread."""
    return HoudiniLocalAgentPanel()


class HoudiniLocalAgentPanel(QtWidgets.QWidget):
    """Capture read-only context and display a Local Agent PATCH without execution."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("houdini_local_agent_experimental_panel")
        self.setProperty("houdiniStyle", True)
        self._network_manager = QtNetwork.QNetworkAccessManager(self)
        self._health_reply: QtNetwork.QNetworkReply | None = None
        self._generate_reply: QtNetwork.QNetworkReply | None = None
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

        patch_group = QtWidgets.QGroupBox("Generated PATCH")
        patch_layout = QtWidgets.QVBoxLayout(patch_group)
        self.patch_output = QtWidgets.QPlainTextEdit()
        self.patch_output.setReadOnly(True)
        self.patch_output.setMinimumHeight(240)
        self.patch_output.setPlaceholderText("Generated PATCH JSON appears here. It is never executed.")
        self.patch_output.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.patch_output.setFont(
            QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        )
        patch_layout.addWidget(self.patch_output)
        layout.addWidget(patch_group, 1)

        status_group = QtWidgets.QGroupBox("Status / errors")
        status_layout = QtWidgets.QVBoxLayout(status_group)
        self.status_output = QtWidgets.QPlainTextEdit()
        self.status_output.setReadOnly(True)
        self.status_output.setMinimumHeight(100)
        status_layout.addWidget(self.status_output)
        layout.addWidget(status_group)

        self.generate_button.clicked.connect(self._generate)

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
        if self._generate_reply is not None:
            return
        request_text = self.request_editor.toPlainText().strip()
        if not request_text:
            self._set_status("Enter a request before generating a Local Agent PATCH.")
            return

        try:
            self._require_main_thread()
            context = self._capture_selected_upstream_context()
        except Exception as error:
            self._set_status(str(error))
            return

        payload = json.dumps({"context": context, "request": request_text}).encode("utf-8")
        request = QtNetwork.QNetworkRequest(QtCore.QUrl("%s/generate" % LOCAL_AGENT_URL))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.ContentTypeHeader,
            "application/json",
        )
        reply = self._network_manager.post(request, payload)
        self._generate_reply = reply
        self._set_busy(True, "Generating PATCH from the local Qwen model…")
        reply.finished.connect(lambda: self._handle_generate_reply(reply))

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

    def _handle_generate_reply(self, reply: QtNetwork.QNetworkReply) -> None:
        try:
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                self._set_status(
                    "%s\n%s" % (service_unavailable_message(), reply.errorString())
                )
                self.agent_status_label.setText("○ Local Agent unavailable")
                return
            status = _http_status(reply)
            if status != 200:
                self._set_status(_http_error_message(status, _reply_text(reply)))
                return

            display = build_generation_display(_json_reply(reply))
            self.patch_output.setPlainText(display.patch_text)
            self._set_status(display.status_text)
        except (ValueError, json.JSONDecodeError) as error:
            self._set_status("Could not display the Local Agent response: %s" % error)
        finally:
            self._generate_reply = None
            self._set_busy(False)
            reply.deleteLater()

    def _set_busy(self, busy: bool, message: str | None = None) -> None:
        self.generate_button.setEnabled(not busy)
        self.generate_button.setText("Generating…" if busy else "Generate")
        if message is not None:
            self._set_status(message)

    def _set_status(self, message: str) -> None:
        self.status_output.setPlainText(message)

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
