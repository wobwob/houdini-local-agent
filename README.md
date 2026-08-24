# Houdini Local Agent

Houdini Local Agent is an experimental Houdini Python Panel that asks a local
Qwen model for a structured Houdini Chat Bridge PATCH, checks that PATCH, and
leaves execution to an explicit user action.

It is a companion to, not a replacement for, the separate Classic Houdini Chat
Bridge. The Classic Bridge remains the only component that can mutate a Houdini
scene. This repository owns the panel, local FastAPI service, request models,
and proposal-preparation flow.

## Status and safety

This is experimental software intended for development use. The normal workflow
is deliberately manual at the final step:

`Start Service → Generate → Ready to execute → Execute`

Generate first creates a small, bounded plan (at most eight stages), then
automatically builds and locally validates one PATCH fragment per stage. Earlier
accepted fragments stay frozen if the current stage needs its bounded semantic
repair. If both output budgets still truncate one stage, the panel automatically
divides only that stage into smaller bounded steps (up to the global stage
limit). The panel assembles the fragments into one complete PATCH only after
every stage passes; it does not execute intermediate stages or mutate the
scene. That complete PATCH then runs the existing local semantic validation,
Classic Bridge dry-run validation, and bounded repair/review preparation.
For a staged proposal, a failed Bridge Check is mapped from Bridge's structured
operation index back to its producing stage. The panel repairs the earliest
affected fragment only, keeps all other accepted fragments frozen, rebuilds the
displayed canonical PATCH, and checks again so downstream cascade errors can
disappear naturally. A stage gets at most two such Bridge repairs and the
existing global automatic-repair guard still applies. Manual full-PATCH Repair
remains available as a fallback. For an operator/parameter diagnostic on a
planned node, trusted panel code also inspects only that exact installed SOP
type definition. The repair receives its actual type name and bounded parameter
tuple/component metadata, not a guessed alias catalog.

Create-HDA plans additionally carry a small machine-readable lifecycle role for
each stage. The Local Agent validates `asset_structure → internal_geometry /
internal_controls / organization → hda_conversion → hda_interface` before it
generates a PATCH. An invalid order receives one fresh plan correction; a
second invalid plan needs attention without generating any stage. Once the
asset-structure fragment is accepted, its one generated subnet ref is frozen as
Local-Agent-only metadata and supplied to every later internal/conversion/
interface stage. It is never added to the Classic Bridge PATCH.
That asset-structure fragment may only create the subnet and position/comment
it. It cannot use `set_parameter` to imitate controls on the normal subnet;
controls are installed only after conversion by the interface stage.
**Execute is never automatic**: it performs one final Classic Bridge dry-run
before requesting the Bridge to apply the exact reviewed PATCH. Use normal
Houdini Undo if an executed proposal needs to be reverted; an HDA library file
is external and may remain after scene Undo.

After a successful execution of a one-stage **simple** plan, the panel may show
up to three **Next ideas** based on freshly exported Houdini context. Choosing
an idea only fills the Request field; it does not generate, execute, or alter
the saved requirements. Multi-stage plans never request follow-up ideas.

The service and Ollama use localhost only:

- Local Agent FastAPI: `127.0.0.1:8765`
- Ollama: `127.0.0.1:11434`
- Default model: `qwen3.5:9b`

No model request is sent to a remote service by this project. The panel does
not start shells or control a model process; its fixed QProcess launcher starts
only the local Uvicorn service. See [the architecture](docs/architecture.md)
for the component boundary.

## Install and start

The development checkout expects a virtual environment at `.venv` and a local
Ollama installation with `qwen3.5:9b` available. Register the independent
Houdini package from this repository, then restart Houdini:

```bash
.venv/bin/python scripts/install_dev.py --prefs-dir "$HOUDINI_USER_PREF_DIR"
```

Open **Houdini Local Agent [EXPERIMENTAL]** from Houdini's Python Panels menu,
then use **Start Service**. It starts a service owned by that Houdini session;
the panel will stop that owned process when Houdini exits, but will not stop an
externally running service on the same port. A legacy orphan from an older
plugin version cannot safely be distinguished from an external service and
must be stopped manually once.

For service debugging only, the equivalent command is:

```bash
.venv/bin/uvicorn houdini_local_agent.service:app \
  --app-dir src \
  --host 127.0.0.1 \
  --port 8765
```

Normal panel use does not require that command.

## Modeling requirements

The visible **Requirements** checkboxes are saved with QSettings and are sent
as a typed six-boolean object with every new proposal. The panel freezes the
selection into that proposal's lineage, so changing a checkbox after Generate
only affects a later Generate.

- **Controller NULL** asks for centralized wire-free procedural controls when
  appropriate; a controller is not a SOP geometry input.
- **Comments** asks for concise comments on non-obvious module intent.
- **Cleanup** permits removal only of clearly obsolete affected branches.
- **Network Boxes** asks for focused, fitted black module boxes where the
  proposal is sufficiently modular. Generated boxes use the Bridge-compatible
  RGB value `[0.0, 0.0, 0.0]`; optional Bridge fields are omitted rather than
  serialized as `null`.
- **Object Merges** is an architectural preference for meaningful module or
  container boundaries, not a request to replace normal local SOP wires.
- **Create HDA** authors the result as a reusable Houdini Digital Asset. The
  HDA node is its controller, so **Controller NULL** is cleared and unavailable
  while this requirement is selected. The panel asks Houdini for its installed
  default HDA extension and freezes that value with the proposal; generated
  libraries normally use `$HIP/hdas/<asset-name>.<extension>`. Use disposable,
  new asset names while experimenting: HDA libraries are external files and
  normal scene Undo does not reliably remove them.

Create-HDA proposals are locally checked for relationships visible directly in
the PATCH: the target must be a planned subnet, internal construction and
Network Box organization must precede conversion, and a generated HDA interface
must follow `create_hda` on the same asset. Internal-stage SOPs and Network
Boxes must use that frozen subnet as their actual `parent`; no supposed HDA
internal may be created in the outer current network. Installed Houdini remains the
authority for actual operator and parameter names. During mapped stage Bridge
Repair, the panel reads bounded metadata for only the affected planned SOP
types, caches it for the panel session, and sends it as ephemeral repair context.
The metadata is never stored in proposal requirements or included in the PATCH.

The explicit request always wins over a preference. For example, a request to
change one existing parameter and create no nodes does not gain a controller
Null merely because that checkbox is selected.

## Diagnostics and limitations

Diagnostics is collapsed by default. It contains the service state, local
schema validation, automatic preparation history, and manual Check/Repair/
Review fallback controls. It does not make those actions part of the normal
workflow.

Current limitations include a deliberately partial Local Agent PATCH schema,
the experimental nature of local model output, and context guarding based on
the selected SOP network rather than a full scene fingerprint. A final dry-run
reduces risk but cannot detect every same-container semantic change that still
passes Bridge validation. Reference image input is planned but not implemented
yet; there is no image picker, image payload, screenshot context, or vision
model support.

Intent Repair remains a complete-PATCH repair and can theoretically encounter
an output limit on a very large proposal; stage-local Intent Repair is not part
of this milestone.

More detail is available in the [user guide](docs/user-guide.md) and
[architecture](docs/architecture.md).

## Development checks

Run the focused test suite and compilation check from the repository root:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
PYTHONPATH=src .venv/bin/python -m compileall src tests
```

The separate Classic Houdini Chat Bridge is intentionally not modified by this
repository.
