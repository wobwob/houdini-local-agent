# Houdini Local Agent architecture

## Current proposal pipeline

```text
Houdini panel
    ↓ context export
FastAPI localhost service
    ↓ Ollama / qwen3.5:9b
bounded GenerationPlan (1–8 stages)
    ↓ one new PATCH fragment per stage, with prior accepted operations
    ↓ output-truncated stage only: bounded child-stage split and retry queue
    ↓ cumulative local semantic validation / bounded current-stage repair
assembled complete PATCH
    ↓ existing local semantic validation
Classic Bridge dry-run
    ↓ staged proposal: earliest mapped stage-only Bridge repair → reassemble → revalidate → Check
    ↓ non-staged/manual fallback: bounded complete-PATCH Bridge repair (when needed)
Intent Review
    ↓ bounded Intent repair (when needed)
READY
    ↓ explicit manual Execute
final Classic Bridge dry-run
    ↓
Classic Bridge execution
    ↓ simple one-stage plans only: refreshed context → optional follow-ups
```

The panel exports read-only selected/upstream context or the whole current SOP
network. Current Network reuses Classic Bridge's read-only current-network
inspection and makes an empty container explicit without creating a seed node.
The FastAPI service
listens at `127.0.0.1:8765` and requests Ollama at `127.0.0.1:11434` using
`qwen3.5:9b`. The model returns Pydantic-constrained PATCH data, not Python or
shell commands.

`POST /plan` returns `GenerationPlan {summary, complexity, stages}` with one
to eight uniquely identified stages. Each stage carries one small structured
role: `general`, `asset_structure`, `internal_geometry`,
`internal_controls`, `organization`, `hda_conversion`, or `hda_interface`.
For Create HDA, the service validates exactly one late conversion stage, all
internal roles before it, and any interface role after it before stage PATCH
generation begins. An invalid HDA plan gets one fresh planning correction with
the exact lifecycle error; a second invalid plan is rejected without generating
PATCH operations. The panel freezes the valid plan, its original
context/request/requirements/HDA metadata, and the accepted operations. It then
calls `POST /generate-stage` sequentially; each call receives the full plan,
the active stage, prior accepted operations, and (after asset structure) the
frozen Local-Agent-only asset subnet ref, but returns only that stage's new
operations. The service validates the cumulative PATCH and explicit role/container
facts after every stage.
If it fails, `POST /repair-stage` receives the exact semantic errors and may
replace only the current fragment twice; earlier accepted fragments never
change. If both bounded outputs for one stage end with `done_reason: "length"`,
`POST /split-stage` returns only two or more fresh child-stage descriptions;
the panel replaces that queue entry without accepting any partial output. Split
depth is capped at two, each failed stage has one split attempt, and the whole
queue is capped at twelve stages. No stage is sent to Classic Bridge and no
stage mutates Houdini.

Each accepted fragment is retained with Local-Agent-only operation provenance;
the ordinary assembled PATCH deliberately contains no provenance fields. Classic
Bridge returns structured zero-based `errors[].operation_index` values. The
panel maps those indices to fragment ownership, selects only the earliest
affected stage, and calls `POST /repair-stage-bridge` with frozen earlier
operations, the bad fragment, later stage summaries, exported ids consumed by
later stages, and the exact mapped diagnostics. For each diagnostic's indexed
operation, symbolic-ref provenance maps the affected planned node back to its
exact SOP type. Trusted Houdini-side code inspects only those types through the
SOP type category and parameter template group, returning bounded plain-JSON
actual type and tuple/component metadata. The service prompt treats that
installed metadata as authoritative and receives no unrelated type catalog. It
never asks this endpoint to return a full PATCH. A successful replacement is
cumulatively validated with
the frozen later operations, then the canonical assembled PATCH is rebuilt for
both Proposal display and the next Bridge Check. This root-first schedule lets
cascaded later reference errors disappear before another fragment is repaired.
Each stage has at most two Bridge repairs; the six-operation global automatic
repair guard remains in force. If a check has no mappable operation index or a
stage exhausts its limit, the proposal needs attention and manual full-PATCH
Repair remains the controlled fallback.

Ollama budgets are explicit: plan 700 tokens, normal stage 2200, one
length-only stage retry at 3200, stage split 700, full-PATCH repair 4200,
review 900, and follow-ups 500. A `done_reason: "length"` response is discarded before schema
or semantic validation. Only a stage gets one fresh retry at the larger budget;
a second length stop remains a safe service error rather than a partial PATCH.

After successful manual execution, a simple one-stage plan captures fresh
read-only Houdini context and may call `POST /followups`, which returns zero to
three title/prompt pairs. The panel only inserts a selected prompt into the
Request editor. Follow-up failures cannot alter the already-recorded execution
state, and multi-stage plans do not invoke this endpoint.

There are two separate Python runtime boundaries. Houdini embedded Python owns
the panel, Qt/HOM integration, Classic Bridge adapter, lifecycle state, and the
stdlib-only `RequirementSelection`. The external checkout `.venv` owns
FastAPI, Pydantic request/response schemas, Uvicorn, and Ollama access.
Requirements cross from the panel to the service only as JSON via
`RequirementSelection.to_dict()`; Houdini does not import Pydantic service
models. When **Create HDA** is selected, the panel additionally performs the
fixed trusted capability query `hou.hda.defaultFileExtension()`. Its result is
stored as stdlib `HdaEnvironment` proposal metadata and crosses the boundary as
JSON. During mapped stage Bridge Repair, a separate fixed read-only helper may
inspect an exact affected type with `hou.sopNodeTypeCategory()`, `nodeTypes()`,
and its parameter template group. It creates no node, performs no mutation or
undo operation, exposes no model-callable discovery endpoint, and caches only
in memory for the panel session. This metadata is ephemeral repair context, not
QSettings, requirements, proposal state, or PATCH content. The service never
imports `hou`, and no arbitrary HOM or Python execution is exposed.

## Proposal lineage and safety

A proposal stores its original formatted context, user request, typed modeling
requirements, trusted HDA environment metadata, and current complete PATCH. A
repair replaces the PATCH revision but reuses those frozen values. Local
Semantic Validation, Bridge-error, and Intent-review repairs therefore see the
same request intent and selections. Checkbox changes after Generate are saved
for later use but cannot silently alter the active proposal.

Automatic preparation is bounded: Local Semantic and Intent repairs each
permit at most two attempts; complete-PATCH Bridge fallback remains limited to
two attempts per PATCH revision; and stage-aware Bridge repair is limited to
two attempts for each stage revision. Every automatic repair increments the
shared six-operation generation guard. A malformed proposal remains before Bridge
Check until it passes local validation; after either bound, Diagnostics retains
the exact error list and offers the normal manual Repair fallback. It never
reaches Execute automatically.

Classic Houdini Chat Bridge is the sole mutation authority. Its dry-run checks
the exact current PATCH before readiness and once more directly before manual
execution. The Local Agent panel itself performs no HOM mutation calls.

## HDA proposal contract

The Local Agent mirrors the existing Classic Bridge HDA actions exactly. A
proposal creates a normal `subnet` node, parents all internal SOPs to that node,
and builds its stable output inside it. It then uses `create_hda` with `node`,
`type_name`, `label`, `file_path`, `min_inputs`, and `max_inputs`, followed by
`install_hda_parameter_interface` on that exact same node reference with
`node`, `templates`, and `mode: "replace"`. Network Box references remain
distinct from node references and are valid only in
`add_nodes_to_network_box.box`; a box can never be the asset, an HDA interface
target, a SOP parent, or a connection endpoint. The local validator checks this
reference-kind and ordering safety only; it intentionally does not simulate
Houdini connection occupancy or merge topology.
It additionally rejects a planned non-subnet `create_hda` target, an HDA
interface before conversion on the same generated asset, child/internal
organization after conversion, and a planned Network Box whose known container
does not match the known parents of nodes added to it. It does not translate
installed-Houdini operator aliases or parameter names.

For a single Create-HDA workflow, the accepted `asset_structure` fragment must
create exactly one subnet; the only other permitted work is positioning or
commenting that same subnet. Ordinary `set_parameter` is forbidden there,
because the normal pre-conversion subnet does not yet own the future HDA
controls. Its symbolic id becomes frozen staged-generation metadata, never a
Classic Bridge PATCH field. `internal_geometry`,
`internal_controls`, and `organization` fragments receive that exact id and are
locally constrained to use it as the real parent for newly created internals and
Network Boxes. `hda_conversion` may create the HDA only for that id and cannot
introduce geometry, boxes, or expressions; `hda_interface` may install only its
post-conversion interface and is where requested exposed controls are created.
Internal relative `set_expression` links may precede conversion so they can
refer to those future asset controls. Split children inherit their parent role,
and both semantic and stage-aware Bridge repair retain the frozen role/ref
constraints.

Classic Bridge treats several fields as omission-only defaults rather than
nullable values. Local Agent's HDA template schema rejects explicit `null` for
optional template values such as `help`, `hidden`, `tags`, defaults, bounds,
and strictness flags; serialization uses `exclude_none=True` at the Bridge
boundary. `create_network_box.color` rejects `null` and accepts only three
normalized numeric components; generated logical boxes explicitly use
`[0.0, 0.0, 0.0]`. This narrow serialization conversion is applied to the exact
Proposal that is displayed, checked, reviewed, and eventually executed.
The HDA definition receives the user-facing controls; its node is the
controller, so a finished HDA proposal cannot also select an internal
parameter-only Controller NULL.

The panel freezes the discovered default extension with the generated context,
request, and requirements. Generate, Bridge Repair, Intent Review, and Intent
Repair receive that same metadata, so the model has no reason or authority to
guess `.hda`, `.hdalc`, or `.hdanc`. Prompts prefer a new
`$HIP/hdas/<lowercase-asset-name>.<default-extension>` library and preserve
Classic Bridge's no-overwrite collision policy. HDA files are external to the
scene and are not guaranteed to be removed by scene Undo.

## Service ownership and privacy boundary

The QProcess service manager starts one fixed Uvicorn command from this
checkout's `.venv`, with `PYTHONHOME` removed and `PYTHONPATH` pinned to this
checkout's `src`. Service ownership is session-scoped:

- a service started by this panel is **owned**, can be stopped with Stop
  Service, and is terminated during the Qt application's `aboutToQuit` signal;
- a healthy service already listening on the port is **external** and is never
  stopped by the panel (and is labelled `(external)` in the panel);
- a non-Local-Agent port conflict is reported rather than displaced.

The project uses only loopback networking between panel, service, and Ollama.
It does not launch or manage an Ollama/model process, use a shell command to
launch the service, or make a remote model request.

The shutdown hook is installed once on the session singleton. At Houdini exit
it calls `terminate()` only on its retained owned `QProcess`, waits 350 ms, then
uses `kill()` on that same process if necessary. It never looks up a port or
PID. A service orphaned by a version before this hook cannot safely be told
apart from an intentional external service in a later session and must be
stopped manually once.

## Modeling requirements

The panel sends a strict `requirements` object with `controller_null`,
`comments`, `cleanup`, `network_boxes`, and `object_merges` booleans. Prompt
guidance is included at Generate, Bridge Repair, Intent Review, and Intent
Repair. The explicit user request remains higher priority than a preference.

The Local Agent schema exposes Classic Bridge-compatible node comments and
Network Box operations used by this milestone: `create_network_box` creates a
black box by default and `add_nodes_to_network_box` can fit affected contents.
The schema remains intentionally partial; a model must not invent unavailable
PATCH actions.

## Known limitations and future work

The context guard detects an SOP network path change, not every same-container
scene mutation. A final preflight still may not reveal semantic staleness that
remains valid to the Bridge; regenerate after significant surrounding edits.

Reference image input is planned but not implemented yet. There is no image
upload, base64 transport, screenshot context, or vision model in the current
pipeline. Optional future service auto-start is also not assumed: the current
user-facing control is explicit **Start Service**.

The model produces structured output but does not replace human review. No
private chain-of-thought or model reasoning is stored or displayed.
