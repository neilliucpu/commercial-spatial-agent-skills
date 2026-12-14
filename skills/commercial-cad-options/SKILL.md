---
name: commercial-cad-options
description: Present four structured alternatives (recommended, local standard, model intent, custom) when a 2D commercial floor plan involves substantive design trade-offs, continuing reversibly with the recommended path if unselected. Skip when rerunning fixed schemes, cleaning lines, or running read-only audits.
---

# Make Design Trade-Offs Explicit

Use when changing room bays, concealing columns, trading away local space, swapping seating types, shifting circulation, or when draft and 3D model intent materially conflict. Combine multiple rooms affected by a single decision into one choice card. Explain consequences clearly before mass-copying layout changes. Write four concise options in the user's language, optionally with a scoped diagram.

1. **Recommended**: State how you plan to draw it, which functions are preserved, what trade-off is paid, and at least one verifiable metric.
2. **Local Standard Practice**: Cite applicable local template drawings, review criteria, or verified details, explaining how placement/checking differs from the recommendation (state `"No applicable reference sample"` if none exists). Never claim equal bay widths are a standard requirement when the local code does not require them; state clearly if two methods coincide.
3. **Model Intent**: Describe the preserved spatial feel or door-glazing rhythm and how it conforms to existing property columns and windows. Mark as lacking reference if no usable model exists. Never shift structural columns using 3D model coordinates.
4. **Custom Specification**: Invite the user to specify preserved bays, functions, or preferred methods. Execute directly if an explicit decision already exists; avoid repetitive prompts.

Use your client's non-blocking question prompt when available (presenting Options 1–3 plus free-text Option 4, without adding a redundant "Other" if the client provides one). When interactive prompts are unavailable, present the four options in plain text, explicitly noting `"Proceeding reversibly with Option 1 while awaiting selection."` Continue independent work and allow reasonable response time; record `"default"` (never `"user"`) when continuing on the recommended trial. If the user later picks another option, recompute only affected shared partitions, adjacent rooms, and sheets.

Default continuation covers reversible layout trials only. Existing uses, structural elements, and approved hard constraints remain locked. Missing data, demolition authorization, and formal issue sign-off cannot be bypassed by default continuation. Isolate hard local conflicts rather than blocking unrelated zones; if the user selects an option lacking evidence, list the exact missing inputs while keeping prior trials intact.

## Decision Ledger

Run `flow.py options <question.json> <decision.json>` to generate a choice card and default trial record. Pass `--choice 2 --prior <old_decision.json>` to switch options, or `--choice 4 --custom "<details>"` to record custom instructions. The script does not send messages; record user choices only after explicit user confirmation. Preserve prior same-condition choices when `--choice` is omitted; re-verify when the underlying question hash changes.

See [Option Example](references/south.json) for schema fields (`basis` records provenance; `feasible` is evaluated against project constraints; missing evidence uses `reason`). Proceed to layout trials only when `action` is `draft`; verify custom instructions on `check_custom`, wait for missing inputs on `hold_selection`, and isolate blocked zones on `hold_affected_only`. Read-only audits and reruns never generate new design decisions.
