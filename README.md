# Houdini Local Agent

Houdini Local Agent is a Houdini Python Panel for proposing ordinary SOP-network
changes with a local Ollama model. It produces a structured Classic Houdini Chat
Bridge PATCH, validates it, and leaves scene mutation to an explicit user
action. The separate Classic Bridge remains the sole component that can mutate
a Houdini scene.

## Stable simple-agent workflow

`Start Service → choose Context → choose optional Requirements → Generate → automatic validation/review → Ready → Execute`

Normal **Generate** requests one complete, bounded PATCH from `POST /generate`.
The panel then runs Local Semantic Validation, a real Classic Bridge dry-run,
up to two bounded full-PATCH Bridge repairs, Intent Review, and up to two
bounded Intent Repairs. **Execute is never automatic.** It runs one fresh
Classic Bridge dry-run immediately before applying that exact reviewed PATCH.

The direct PATCH budget is deliberately bounded. If a request exceeds it, the
panel asks you to break the work into smaller modeling requests; it does not
switch to staged generation.

## HDA and staged work

HDA generation and staged planning are experimental and parked on
`wip/hda-experiments-2026-08-24` (tag `wip-hda-2026-08-24`). They are not
supported by the normal `stable/simple-agent` UI: there is no **Create HDA**
requirement and normal Generate never calls `/plan`, `/generate-stage`, or
stage-repair endpoints. Dormant implementation code remains temporarily to
avoid a risky deletion of shared infrastructure.

## Install and service lifecycle

The development checkout expects `.venv` and a local Ollama installation with
at least one model installed separately. Register the Houdini package, then restart Houdini:

```bash
.venv/bin/python scripts/install_dev.py --prefs-dir "$HOUDINI_USER_PREF_DIR"
```

Open **Houdini Local Agent** from Houdini's Python Panels menu and press
**Start Service**. The panel does not auto-start its service or Ollama. A
panel-owned service survives panel close/reopen and is stopped when Houdini
exits. An already-running service is labelled external and is never stopped by
Houdini. The fixed launcher sanitizes `PYTHONHOME` for its child process.

For debugging only, start the service manually:

```bash
.venv/bin/uvicorn houdini_local_agent.service:app \
  --app-dir src --host 127.0.0.1 --port 8765
```

The Local Agent service uses `127.0.0.1:8765`; Ollama uses
`127.0.0.1:11434`. Structured PATCH output uses `think: false` and reports
specific local-model failures such as timeouts, HTTP errors, invalid structured
output, and truncated output. A failed proposal request does not by itself mean
the Uvicorn service is unhealthy.

## Local model selection

When the Local Agent becomes healthy, **Model** lists only names returned by
the local Ollama `/api/tags` endpoint. The selector is non-editable and is not
a model installer: the Local Agent never downloads models, browses a catalog,
or uses cloud providers. Its selection is saved with QSettings. Generate
freezes that model into the proposal; later Repair and Intent Review calls stay
pinned to it even if the selector changes. The new selection applies to the
next Generate only.

## Context and requirements

**Current Network** exports the current SOP network, including an explicit
empty-network description for from-scratch work. **Selected + Upstream**
exports a selected SOP and its wired inputs; it asks you to select a node or
switch modes when nothing is selected.

The five visible Requirements are persisted with QSettings and frozen into a
proposal lineage. Changing checkboxes after Generate affects only a later
proposal; repair and Intent Review keep the captured selection.

- **Controller NULL** prefers meaningful, centralized, wire-free,
  parameter-only procedural controls. Implementation SOPs reference its
  controls with parameter expressions; the controller is never wired into the
  geometry chain just to supply empty geometry. A real seed/implementation SOP
  is used when geometry is needed. Explicit instructions such as “do not create
  any new nodes” take precedence.
- **Comments** adds concise notes only for non-obvious purpose or dependencies.
- **Cleanup** removes only confidently obsolete/replaced nodes from the
  requested edit and preserves unrelated branches.
- **Network Boxes** organizes meaningful modules into focused fitted black
  boxes. Box membership is organizational and never changes node parenting.
- **Object Merges** are reserved for meaningful module/container boundaries or
  unreadable long-distance dependencies; clear local SOP wiring stays direct.

## Safety and limitations

Diagnostics is collapsed by default and provides manual Check, Repair, and
Review fallbacks. The service exposes no execute endpoint, no arbitrary HOM,
Python, or shell tool, and Classic Bridge is the only mutation authority.

Reference image input is planned but not implemented yet; there is no image
picker, image payload, screenshot context, or vision-model path.

## Development checks

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
PYTHONPATH=src .venv/bin/python -m compileall src tests
```

See the [user guide](docs/user-guide.md) and [architecture](docs/architecture.md)
for operational details.
