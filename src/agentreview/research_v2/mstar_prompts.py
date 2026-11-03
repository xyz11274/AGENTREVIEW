"""M★ reflection prompts expressed directly against the AgentReview interface."""
from __future__ import annotations

from .program_checks import (ALLOWED_FIELD_TYPES, DEFAULT_IMPORT_WHITELIST,
                             FORBIDDEN_CALLS, FORBIDDEN_ATTRIBUTES)

MSTAR_PROTOCOL = 'mstar-program-evolution-v4'

PATCH_FORMAT = """Write a diagnosis and change summary followed by a V4A program edit:

*** Commit Message
Title: <what changes and why>
- <evidence-based diagnosis>
- <memory design and instruction changes>

*** Begin Patch
*** Update File: program.py
@@ <optional context hint>
 unchanged context
-removed line
+added line
 unchanged context
*** End Patch

Place the markers on their own lines. A space prefixes context, - prefixes removal,
and + prefixes addition. Supply context around each hunk. Apply hunks and repeated
program.py updates in sequence. An empty patch represents an unchanged program.
A complete fenced Python program is the upstream full-replacement representation.
Use actual source lines as context hints, never prose such as "after the terms".
If exact patch context is uncertain, return the entire program in a ```python
fence instead. Do not emit placeholders or omit unchanged functions.
"""


def interface_spec(runtime):
    if runtime.get("source_mode") == "human":
        return f"""HUMAN ORGANIZE-ONLY CONTRACT (human-rule-field-paragraph-v1):
Pure rule dialect: only source.source_id, source.fields (read-only) and source.field_order.
Use local deterministic lists/dicts/string operations and the bounded re facade;
no self, globals/nonlocal, reflection, nested imports, sets or identity-dependent formatting.
Only modify the body of KnowledgeBase.organize(self, source). Preserve every other
AST node, imports, schemas, methods, constants and plan_review. Source is one
immutable Review with source_id, fields (exact original text), and field_order.
Return only dict span plans: source_id, field, start, end, target_roles, group, order.
Indices are strict integer Unicode codepoint half-open intervals in that Review.
Forbidden calls: {", ".join(sorted(FORBIDDEN_CALLS))}.
Forbidden attributes: {", ".join(sorted(FORBIDDEN_ATTRIBUTES))}.
No text/body/summary output. No toolkit calls, generation, network, other sources,
state restoration or persistent mutable state. Partial selection is allowed.
Route to QUAL/CLAR/SIGN/ORIG/POL (multiple allowed), or ALL for unclassified views.
The host refills exact original text, validates routing, rejects globally empty
indexes, builds fresh snapshots, and freezes the same readonly reader and budget.
Historical reviews suggest checks; current-paper criticism needs current evidence.
"""
    raise ValueError("Mstar requires explicit human organize-only runtime; AI induction interface removed")


def reflection_prompt(*, code, score, iteration, interface):
    if "HUMAN ORGANIZE-ONLY CONTRACT" in interface:
        return f"""You evolve deterministic organization rules over immutable human reviews.
Use development scores and trajectories to diagnose span selection, boundaries,
grouping and role routing. Modify ONLY KnowledgeBase.organize's body. Do not
change read, schemas, prompts, imports, plan_review, host validators or data scope.
Partial indexing is allowed; source text is always refilled unchanged by the host.
{interface}
Development score: {score}; iteration: {iteration}
Current program:
```python
{code}
```
{PATCH_FORMAT}
"""
    raise ValueError("Mstar reflection requires the human organize-only interface")


def repair_prompt(*, code, error_type, error_details, interface):
    return f"""Repair the memory program using the concrete execution feedback below.
Preserve the intended memory improvement and produce a complete, executable
program edit. Align each changed expression with the supplied host interface.

{interface}

{PATCH_FORMAT}

<current_program>
```python
{code}
```
</current_program>
<execution_feedback type="{error_type}">
{error_details}
</execution_feedback>
"""
