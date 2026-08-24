# Houdini Local Agent user guide

## Normal workflow

1. Open **Houdini Local Agent** from Houdini's Python Panels menu.
2. Press **Start Service** and wait for the green ready indicator. This is an
   explicit action: Houdini neither starts the Local Agent automatically nor
   enables Ollama/system-service autostart. **Stop Service** stops only a
   service owned by this Houdini session. External services are labelled
   **(external)** and are never stopped by the panel.
3. Choose a local **Model**. The non-editable dropdown lists models already
   installed in local Ollama; it does not download models or use cloud models.
   The selection is saved. Changing it affects the next Generate only: repairs
   and reviews for an existing proposal remain pinned to the model that
   generated it.
4. Choose a context mode. **Current Network** is for an entire SOP container,
   including an empty network and from-scratch generation. **Selected +
   Upstream** is for focused edits and requires a selected SOP node.
5. Optionally select applicable Requirements, then write the request.
6. Press **Generate**. The panel asks the local model for one complete,
   bounded PATCH and automatically runs Local Semantic Validation, Classic
   Bridge Check, bounded Bridge Repair when needed, Intent Review, and bounded
   Intent Repair when needed.
7. When Status says **Ready**, inspect the Proposal if desired and press
   **Execute**. Execute is manual, performs a fresh final Bridge dry-run, then
   asks Classic Bridge to apply the exact PATCH once.

If a direct request is too large for the PATCH budget, Generate reports that
fact and asks you to split the work into smaller modeling requests. It does not
plan, stage, or execute partial work.

## Requirements

Selections are saved with QSettings. Generate freezes the five selections into
the proposal, so Check, Repair, Review, and Intent Repair use the original
selection even if you later change the UI.

- **Controller NULL** creates or uses a role-based centralized controller only
  where it is appropriate. It is parameter-only and wire-free: downstream SOP
  parameters read its controls with expressions, while a real SOP provides any
  geometry needed for cooking. Never wire the controller into a geometry chain
  merely to provide empty geometry. An explicit “do not create any new nodes”
  request wins over this preference.
- **Comments** means short useful node comments for non-obvious architecture or
  dependencies, not comments on every trivial node.
- **Cleanup** permits deletion only of clearly obsolete nodes caused by the
  request. It never authorizes broad cleanup or deletion of unrelated branches.
- **Network Boxes** means logical black boxes around meaningful modules, with
  contents fitted as appropriate. Nodes remain children of their real network;
  box membership is not node parenting.
- **Object Merges** means meaningful assembly/module boundaries or otherwise
  unreadable long-distance dependencies. Local SOP flow remains ordinary wire
  connections, and previews do not justify duplicate Object Merges.

## Diagnostics

Diagnostics is collapsed by default. It shows service facts, local semantic
validation, Bridge Check feedback, automatic preparation history, Intent
Review, and execution status. Manual **Check**, **Repair**, and **Review** are
fallback controls; none of them executes the scene.

The green/amber/red/gray service indicator reports service health separately
from proposal errors. A `/generate` error does not prove that Uvicorn has
stopped; health is determined by `/health`, transport, and owned-process state.

## Examples

Simple existing-network edit:

```text
Set MOVE_BODY Translate Y parameter ty to 2.5.
Do not create any new nodes.
```

From an empty SOP network with **Current Network** selected:

```text
Create a Box SOP named BODY.
Add a Transform SOP named MOVE_BODY below it.
Connect BODY to MOVE_BODY.
Add a final Null named OUT_BODY.
```

For a simple procedural model, enable **Controller NULL** and request
high-level controls such as width, height, and depth. The expected architecture
is a wire-free controller, a real geometry branch reading its controls through
expressions, and a final output node.

## Parked HDA work and current limits

Create HDA is not part of this UI. HDA lifecycle and staged-generation
experiments are parked on `wip/hda-experiments-2026-08-24` and are not the
normal architecture of `stable/simple-agent`.

The proposal is guarded against a changed SOP-network path, but this is not a
full scene fingerprint; regenerate after meaningful same-container edits.
Reference image input is planned but not implemented yet. There is currently no
image picker, image transport, screenshot context, or vision-model path.
