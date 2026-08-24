# Houdini Local Agent architecture

## Stable simple-agent proposal pipeline

```text
Houdini panel
    ↓ read-only Context export
FastAPI localhost service: POST /generate
    ↓ Ollama / qwen3.5:9b, think: false, bounded complete PATCH
Local Semantic Validation
    ↓ bounded full-PATCH semantic repair when needed
Classic Bridge dry-run
    ↓ bounded full-PATCH Bridge repair when needed
Intent Review
    ↓ bounded Intent Repair when needed
READY
    ↓ explicit manual Execute
fresh final Classic Bridge dry-run
    ↓
Classic Bridge execution
```

The panel calls `/generate` for every normal request. It does not call `/plan`,
`/generate-stage`, `/repair-stage`, or `/split-stage`. A truncated direct model
response is a clear small-request boundary, not a reason to enter staged
generation.

The panel captures read-only context using Classic Bridge helpers. **Current
Network** calls the current-network inspector and explicitly reports an empty
SOP container without creating a seed node. **Selected + Upstream** requires a
selected node and exports its upstream graph. The generated network path is
guarded through validation and final execution.

## Trust and mutation boundaries

The Houdini panel is Pydantic-free. Its stdlib `RequirementSelection` crosses
to the service as JSON; service Pydantic models validate the request and PATCH.
Ollama returns schema-constrained data with `think: false`. Error handling
keeps categories such as `ollama_timeout`, `ollama_http_error`,
`structured_output_invalid`, and `ollama_output_truncated` visible without
misreporting a proposal failure as service death.

The panel has no arbitrary HOM, Python, or shell tool. Classic Bridge owns both
the dry-run and the only real mutation. There is no Local Agent execute API.
The manual Execute action re-runs Bridge dry-run against the exact reviewed
proposal before calling Classic Bridge with `dry_run=False`.

## Requirements lineage

The visible simple-agent requirements are Controller NULL, Comments, Cleanup,
Network Boxes, and Object Merges. QSettings persists their UI values. At
Generate, the panel freezes an immutable selection, context, request, and
generated network identity in `CheckLifecycle`. Automatic and manual Repair,
Review, and Intent Repair send that frozen selection rather than live checkbox
values.

Prompt semantics make Controller NULL a wire-free, parameter-only procedural
control architecture, never an empty SOP input. Explicit user scope constraints
override preferences. Comments use supported PATCH actions; Cleanup is narrow;
Network Boxes are black logical organization that never changes node parenting;
and Object Merges are reserved for meaningful boundaries rather than cosmetic
local rewiring.

## Service lifecycle

The FastAPI service listens on `127.0.0.1:8765`; Ollama is reached only at
`127.0.0.1:11434`. Service startup is explicit from the panel. The shared
service manager retains a panel-owned QProcess across panel close/reopen,
removes `PYTHONHOME` from that child environment, stops only its owned child on
Houdini exit, and labels an independently healthy service external. It neither
starts nor configures Ollama autostart.

## Parked experiments and grounding

Staged generation and HDA lifecycle code remain in the repository as parked
experiments on `wip/hda-experiments-2026-08-24` / `wip-hda-2026-08-24`; they are
not reachable through the normal UI. This avoids a destructive removal of
shared schemas and historical tests while keeping the stable workflow simple.

`houdini_capabilities.py` is a bounded, read-only installed-SOP metadata
discovery utility. It is currently wired to the parked stage-aware Bridge
repair path, not general direct simple-agent repair. Generalizing that grounding
for direct full-PATCH Bridge Repair is a recommended follow-up, without alias
dictionaries.

Reference image input is planned but not implemented yet; no image picker,
payload, screenshot context, or vision-model integration exists.
