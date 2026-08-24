# Houdini Local Agent user guide

## Basic workflow

1. Open **Houdini Local Agent [EXPERIMENTAL]** from Houdini's Python Panels.
2. Press **Start Service** and wait for the green ready indicator. It launches
   only the Local Agent service owned by this Houdini session. **Stop Service**
   is available only for that owned service; it also stops when Houdini exits.
   An external service is labelled **(external)** and is never stopped by the
   panel.
3. Choose a context mode:
   **Current Network** exports the current SOP container and all of its direct
   child nodes. Use it for from-scratch work, including an empty SOP network.
   **Selected + Upstream** exports the first selected SOP node and its wired
   upstream dependencies; use it for a focused edit of an existing branch.
   If nothing is selected in that mode, select a node or switch explicitly to
   Current Network.
4. Write a clear request, then choose any applicable modeling requirements.
5. Press **Generate**. The panel first makes a short plan, then automatically
   generates and cumulatively validates its PATCH fragments in order. The plan
   is not a sequence of scene edits: nothing is executed or changed in Houdini
   until you later choose Execute. If a stage reaches both bounded output
   limits, the panel can divide that stage into smaller automatic steps while
   preserving earlier accepted work. When all stages pass, it combines them
   into one PATCH and continues the normal Bridge validation and Intent Review.
   If Bridge Check fails, the panel identifies the earliest stage that produced
   a failing operation, repairs only that fragment (up to two attempts for that
   stage), rebuilds the displayed Proposal, validates it locally again, and
   re-runs Check. Later cascade errors are rechecked rather than repaired from
   stale diagnostics.
6. When Status says **Preparing**, validation or a bounded repair/review pass
   is still underway. When it says **Ready to execute**, the exact proposal has
   passed the current preparation gates.
7. Inspect **Proposal** if desired, then press **Execute**. Execute is always
   manual and performs a final dry-run first.
8. Use Houdini Undo normally if you want to revert an executed result. HDA
   library files are external and may remain after scene Undo.

For a successful simple, single-stage request, **Next ideas** can appear below
Execute. They are optional suggestions based on a fresh export of the scene
after execution. Clicking one only replaces the Request text; it never starts
Generate or Execute and it leaves the requirements unchanged. Multi-stage
plans deliberately do not ask for follow-up suggestions.

## Modeling requirements

Selections persist when the panel or Houdini is reopened. Each new Generate
captures all six selections as one typed request object. Repairs and reviews
reuse that frozen selection, even if you change the checkboxes while a proposal
is visible.

- **Controller NULL**: prefer a meaningful centralized, parameter-only
  controller Null for procedural controls where appropriate. It is not wired
  into a SOP geometry chain. An explicit no-new-nodes request takes precedence.
- **Comments**: add short useful comments for non-obvious modules or
  dependencies, rather than comments on every SOP.
- **Cleanup**: remove only branches that are clearly obsolete because of the
  requested change; unrelated working branches are preserved.
- **Network Boxes**: organize meaningful modules into focused black boxes and
  fit affected contents. Generated boxes use Bridge-compatible black RGB
  `[0.0, 0.0, 0.0]`; optional fields are omitted, never represented by `null`.
- **Object Merges**: use only for real module/container boundaries or unclear
  long-distance dependencies; ordinary local data flow stays wired normally.
- **Create HDA**: build the requested network as a reusable Houdini Digital
  Asset with a small, meaningful exposed interface. The finished HDA node is
  the controller, so enabling Create HDA clears and disables **Controller
  NULL**. Houdini's installed default HDA extension is discovered by the panel
  before Generate and frozen for all repairs and reviews. Unless you explicitly
  request a different path, the proposal uses
  `$HIP/hdas/<lowercase-asset-name>.<installed-extension>`.

HDA creation writes an external library file. During experimentation, use a
new/disposable asset name and confirm it in the Proposal before Execute: normal
scene Undo is not guaranteed to remove the created HDA library file.

For Create HDA, internal geometry, output, and internal Network Box organization
must appear before `create_hda`; the interface then follows on the same asset.
Before any PATCH fragment is generated, the panel validates the plan's compact
roles: asset structure, internal geometry, internal controls/expressions,
organization, conversion, and interface. A bad HDA order gets one fresh plan
correction; a second invalid plan needs attention without generating or
executing a stage. Once asset structure is accepted, its single generated subnet
ref is frozen as Local-Agent-only metadata. Later internal SOPs and Network
Boxes must use it as their actual `parent`, while conversion/interface stages
must target it. The panel rejects obvious PATCH-only violations of that order or
a Network Box whose container does not match the planned nodes it contains. The
asset-structure stage itself can only create, position, or comment that one
normal subnet; it cannot set pretend custom controls before conversion. Those
controls are installed by the later interface stage, while internal relative
expressions may be prepared before conversion.

Houdini Bridge remains authoritative for installed operator and parameter
names. If Bridge Check maps such an error to a generated stage, the panel reads
bounded metadata for only the affected planned SOP type and supplies its exact
installed parameter components to the automatic stage repair. Diagnostics show
only a concise inspection count. This read-only metadata is cached for the
panel session and is not saved in settings or inserted into the PATCH.

## Service status colors

- Green: ready and reachable.
- Amber: starting, stopping, or working on a local-model request.
- Red: unavailable or a port conflict prevented a verified Local Agent.
- Gray: initial or stopped/unknown state.

The endpoint is `127.0.0.1:8765`; the local model endpoint is
`127.0.0.1:11434`. These are loopback-only addresses.

## Diagnostics and manual fallback

Open **Diagnostics** to inspect service output, local semantic validation,
Classic Bridge Check results, automatic preparation history, Intent Review, and
execution output. Manual **Check**, **Repair**, and **Review** appear there
only as controlled fallback actions. They do not execute anything.

The normal path remains Generate → Ready → Execute. Execute never occurs in an
automatic callback.

Manual Repair is a complete-PATCH fallback for compatibility and Intent Review.
On a very large proposal it can still be constrained by a model output limit;
stage-local Intent Repair is not yet implemented.

An old panel-owned service left by a version before shutdown cleanup cannot be
distinguished safely from a deliberately external service in a new Houdini
session. Stop that one-time orphan manually; future services started by this
panel are cleaned up on Houdini exit.

## Example requests

Simple existing-network edit:

```text
Set MOVE_BODY Translate Y parameter ty to 2.5.
Do not create any new nodes.
```

Procedural network request:

```text
Create a simple procedural table with adjustable width, depth, height,
and top thickness. Position the main output clearly in the Network Editor.
```

For the procedural example, Controller NULL, Comments, Cleanup, and Network
Boxes may be useful. Inspect the Proposal before Execute; exact node names are
not the acceptance criterion.

## Current limits

The proposal is guarded against a changed SOP network path, but this is not a
full scene fingerprint. A valid same-container change can still be semantically
stale, so regenerate when the surrounding network has materially changed.

Reference image input is planned but not implemented yet. There is currently no
image picker, image transport, screenshot context, or vision-model path.
