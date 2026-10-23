"""Host validation/materialization of evolvable human-review span plans.

Candidate Python is only executed through SandboxSession in a child process.
No candidate state is returned as a human memory snapshot.
"""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path

from .constants import ROLES
from .human_review_source import HumanSourceError, text_sha256, validate_source
from .io import file_sha256, value_sha256
from .program_checks import static_check

SEED_ID = "human-rule-field-paragraph-v1"
ORGANIZATION_PROTOCOL = "human-organization-plan-v1"
SEED_PATH = Path(__file__).parent / "seeds" / "human_rule.py"
SPAN_FIELDS = {"source_id", "field", "start", "end", "target_roles", "group", "order"}
MAX_SPANS = 10000
MAX_PROGRAM_BYTES = 262144
MAX_AST_NODES = 20000
_PURE_BUILTINS = {
    "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "float", "int",
    "isinstance", "len", "list", "max", "min", "range", "reversed", "round",
    "slice", "sorted", "sum", "tuple", "zip", "ValueError", "TypeError",
}
_PURE_METHODS = {
    "append", "capitalize", "casefold", "center", "clear", "copy", "count",
    "endswith", "expandtabs", "extend", "find", "get",
    "group", "groups", "index", "insert", "isalnum", "isalpha",
    "isascii", "isdecimal", "isdigit", "isidentifier", "islower", "isnumeric",
    "isspace", "istitle", "isupper", "items", "join", "keys", "lower", "lstrip",
    "partition", "pop", "remove", "removeprefix", "removesuffix", "replace",
    "reverse", "rfind", "rindex", "rjust", "rpartition", "rsplit", "rstrip",
    "setdefault", "sort", "span", "split", "splitlines", "start", "end", "startswith",
    "strip", "swapcase", "title", "update", "upper", "values", "zfill",
}
_RE_FUNCTIONS = {"findall", "finditer", "fullmatch", "match", "search", "split", "escape"}


class HumanOrganizationError(ValueError):
    failure_category = "candidate"


def _validate_rule_language(method):
    """Use an explicit pure-rule language, rather than treating Python as a sandbox.

    The immutable outer AST alone does not prevent a method from monkeypatching
    imported modules/classes or following a library's references to os/sys.
    Only local containers, pure string operations and a narrow re facade exist
    in this language. Resource confinement still applies in the child process.
    """
    nodes = [node for statement in method.body for node in ast.walk(statement)]
    locals_ = {node.id for node in nodes if isinstance(node, ast.Name)
               and isinstance(node.ctx, ast.Store)}
    reserved = _PURE_BUILTINS | {"source", "self", "re"}
    if locals_ & reserved:
        raise HumanOrganizationError("organize cannot rebind its source, builtins or module names")
    allowed_names = locals_ | _PURE_BUILTINS | {"source", "re"}
    parents = {child: parent for statement in method.body for parent in ast.walk(statement)
               for child in ast.iter_child_nodes(parent)}
    forbidden_nodes = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef,
                       ast.ClassDef, ast.Lambda, ast.Global, ast.Nonlocal, ast.With,
                       ast.AsyncWith, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr,
                       ast.Set, ast.SetComp, ast.BitAnd, ast.BitOr, ast.BitXor,
                       ast.JoinedStr, ast.Mod)
    for node in nodes:
        if isinstance(node, forbidden_nodes):
            raise HumanOrganizationError("organize permits only deterministic local rules; nested scopes/imports/state are forbidden")
        if isinstance(node, ast.Name):
            if node.id not in allowed_names or node.id.startswith("_"):
                raise HumanOrganizationError(f"organize cannot access nonlocal name: {node.id}")
            if node.id == "re":
                parent = parents.get(node)
                if not isinstance(parent, ast.Attribute) or parent.value is not node:
                    raise HumanOrganizationError("organize may use re only through direct whitelisted calls")
            if node.id == "source":
                parent = parents.get(node)
                if not isinstance(parent, ast.Attribute) or parent.value is not node:
                    raise HumanOrganizationError("organize may read only the three canonical source attributes")
        elif isinstance(node, ast.Attribute):
            if not isinstance(node.ctx, ast.Load):
                raise HumanOrganizationError("organize cannot assign or delete object/module attributes")
            if isinstance(node.value, ast.Name) and node.value.id == "source":
                if node.attr not in {"source_id", "fields", "field_order"}:
                    raise HumanOrganizationError("organize source exposes only source_id, fields and field_order")
            elif isinstance(node.value, ast.Name) and node.value.id == "re":
                parent = parents.get(node)
                if node.attr not in _RE_FUNCTIONS or not isinstance(parent, ast.Call) or parent.func is not node:
                    raise HumanOrganizationError("organize re access is restricted to direct pure pattern calls")
            elif node.attr not in _PURE_METHODS or node.attr.startswith("_"):
                raise HumanOrganizationError(f"organize method or attribute is outside the pure-rule language: {node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and len(node.value) > 65536:
            raise HumanOrganizationError("organize literal exceeds bounded program limit")


class OrganizationDeadlineExceeded(HumanOrganizationError, TimeoutError):
    """A pure candidate exceeded its compute allowance, not an API outage."""


def _tree_without_organize(code):
    tree = ast.parse(code)
    definitions = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "KnowledgeBase":
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == "organize":
                    definitions.append(child)
    if len(definitions) != 1:
        raise HumanOrganizationError("Human candidate requires exactly one KnowledgeBase.organize")
    organize = definitions[0]
    arguments = organize.args
    if (not isinstance(organize, ast.FunctionDef) or organize.decorator_list
            or [arg.arg for arg in [*arguments.posonlyargs, *arguments.args]] != ["self", "source"]
            or arguments.defaults or arguments.kw_defaults or arguments.kwonlyargs
            or arguments.vararg is not None or arguments.kwarg is not None):
        raise HumanOrganizationError("organize signature must be synchronous (self, source), without decorators")
    _validate_rule_language(organize)
    # Preserve the method's signature as part of the immutable surface, erasing
    # only its body. Every import, instruction, schema, helper and reader stays fixed.
    organize.body = [ast.Pass()]
    return tree


def validate_organize_only_candidate(candidate_path, *, baseline_path=None):
    baseline = SEED_PATH
    if baseline_path is not None and Path(baseline_path).resolve() != SEED_PATH.resolve():
        raise HumanOrganizationError("Human immutable baseline cannot be overridden")
    candidate = Path(candidate_path)
    with candidate.open("rb") as handle:
        raw_code = handle.read(MAX_PROGRAM_BYTES + 1)
    if len(raw_code) > MAX_PROGRAM_BYTES:
        raise HumanOrganizationError("Human candidate exceeds bounded source/AST limits")
    try:
        code = raw_code.decode("utf-8")
        tree = ast.parse(code)
    except (UnicodeDecodeError, SyntaxError, RecursionError, ValueError) as exc:
        raise HumanOrganizationError("Human candidate is not bounded valid Python source") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
        raise HumanOrganizationError("Human candidate exceeds bounded source/AST limits")
    errors = static_check(code)
    if errors:
        raise HumanOrganizationError("Human candidate static check failed: " + "; ".join(errors))
    try:
        actual = _tree_without_organize(code)
        baseline_bytes = baseline.read_bytes()
        expected = _tree_without_organize(baseline_bytes.decode("utf-8"))
        dump = lambda tree: ast.dump(tree, annotate_fields=True, include_attributes=False)
        actual_dump, expected_dump = dump(actual), dump(expected)
    except RecursionError as exc:
        raise HumanOrganizationError("Human candidate AST nesting exceeds finite limits") from exc
    if actual_dump != expected_dump:
        raise HumanOrganizationError("Human evolution may change only KnowledgeBase.organize; reader, schema, policy and instructions are frozen")
    return {"protocol": ORGANIZATION_PROTOCOL, "seed": SEED_ID,
            "program_sha256": hashlib.sha256(raw_code).hexdigest(),
            "baseline_sha256": hashlib.sha256(baseline_bytes).hexdigest(),
            "immutable_ast_sha256": value_sha256(actual_dump)}


def validate_spans(source, plan, *, allow_offline_fixture=False):
    """Validate descriptors, then hydrate exact text from the host's source copy."""
    source = validate_source(source, allow_offline_fixture=allow_offline_fixture)
    if not isinstance(plan, list):
        raise HumanOrganizationError("organize must return a list of span descriptors")
    if len(plan) > MAX_SPANS:
        raise HumanOrganizationError("Organization plan exceeds the finite descriptor limit")
    items = []
    by_span = {}
    for span in plan:
        if not isinstance(span, dict) or set(span) != SPAN_FIELDS:
            raise HumanOrganizationError("Span accepts only source/field/start/end/target_roles/group/order; candidate text is forbidden")
        if span["source_id"] != source["source_id"]:
            raise HumanOrganizationError("organize cannot reference a different Review source")
        field = span["field"]
        if not isinstance(field, str) or field not in source["fields"]:
            raise HumanOrganizationError("Span field is not admitted in this source")
        start, end = span["start"], span["end"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(source["fields"][field]):
            raise HumanOrganizationError("Span requires exact non-bool integer half-open source coordinates")
        text = source["fields"][field][start:end]
        if not text.strip():
            raise HumanOrganizationError("Whitespace-only spans are not valid memory items")
        roles = span["target_roles"]
        if roles == "ALL" or roles == ["ALL"]:
            roles = list(ROLES)
        if (not isinstance(roles, list) or not roles or any(not isinstance(role, str) for role in roles)
                or len(set(roles)) != len(roles)
                or any(role not in ROLES for role in roles)):
            raise HumanOrganizationError("Span requires known target roles or explicit ALL")
        group, order = span["group"], span["order"]
        if not isinstance(group, str) or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", group) is None:
            raise HumanOrganizationError("Span group is a bounded metadata token, never free text")
        if type(order) is not int or not 0 <= order <= MAX_SPANS:
            raise HumanOrganizationError("Span order requires a nonnegative integer")
        key = (field, start, end)
        if key in by_span:
            previous = items[by_span[key]]
            previous["duplicate_routes_removed"] += len(set(previous["target_roles"]) & set(roles))
            previous["target_roles"] = [role for role in ROLES if role in {*previous["target_roles"], *roles}]
            continue
        item = {"source_id": source["source_id"], "paper_id": source["paper_id"],
                "field": field, "start": start, "end": end,
                "target_roles": [role for role in ROLES if role in roles],
                "group": group, "order": order, "text": text,
                "text_sha256": text_sha256(text), "source_sha256": source["source_sha256"],
                "field_sha256": source["field_sha256"][field], "duplicate_routes_removed": 0}
        by_span[key] = len(items)
        items.append(item)
    for item in items:
        item["item_id"] = "hs-" + value_sha256(item)
    return items


def interval_union(intervals):
    result = []
    for start, end in sorted(intervals):
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise HumanOrganizationError("Coverage interval coordinates are invalid")
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], end)
        else:
            result.append([start, end])
    return result


def coverage_report(corpus_or_sources, items):
    items = list(items)
    sources = corpus_or_sources["sources"] if isinstance(corpus_or_sources, dict) else list(corpus_or_sources)
    by_id = {source["source_id"]: source for source in sources}
    if len(by_id) != len(sources):
        raise HumanOrganizationError("Coverage requires distinct source identities")
    lengths = {(source["source_id"], field): len(text) for source in sources for field, text in source["fields"].items()}
    denominator = sum(lengths.values())
    if denominator <= 0:
        raise HumanOrganizationError("Coverage requires nonempty admitted source fields")
    paper_ids = {source["paper_id"] for source in sources}
    intervals = {role: {} for role in ROLES}
    total_lengths = {role: 0 for role in ROLES}
    item_counts = {role: 0 for role in ROLES}
    for item in items:
        source = by_id.get(item.get("source_id"))
        key = (item.get("source_id"), item.get("field"))
        if source is None or key not in lengths:
            raise HumanOrganizationError("Coverage item refers to a foreign source/field")
        start, end = item.get("start"), item.get("end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= lengths[key]:
            raise HumanOrganizationError("Coverage span exceeds original field")
        if item.get("text") != source["fields"][key[1]][start:end] or item.get("text_sha256") != text_sha256(item["text"]):
            raise HumanOrganizationError("Coverage only accepts exact host-hydrated source text")
        roles = item.get("target_roles")
        if not isinstance(roles, list) or not roles or any(role not in ROLES for role in roles):
            raise HumanOrganizationError("Coverage item role is invalid")
        for role in set(roles):
            intervals[role].setdefault(key, []).append([start, end])
            total_lengths[role] += end - start
            item_counts[role] += 1
    merged_by_role = {role: {key: interval_union(spans) for key, spans in fields.items()} for role, fields in intervals.items()}
    global_intervals = {}
    for fields in merged_by_role.values():
        for key, spans in fields.items():
            global_intervals.setdefault(key, []).extend(spans)
    global_intervals = {key: interval_union(spans) for key, spans in global_intervals.items()}

    def metrics(fields):
        covered = sum(end - start for spans in fields.values() for start, end in spans)
        review_ids = {key[0] for key in fields}
        papers = {by_id[source_id]["paper_id"] for source_id in review_ids}
        complete = sum(all(sum(end - start for start, end in fields.get((source["source_id"], field), [])) == len(text)
                           for field, text in source["fields"].items()) for source in sources)
        return {"indexed_characters": covered, "source_characters": denominator,
                "character_coverage": covered / denominator,
                "review_count": len(review_ids), "paper_count": len(papers),
                "review_coverage": len(review_ids) / len(sources),
                "paper_coverage": len(papers) / len(paper_ids),
                "complete_review_count": complete, "complete_review_coverage": complete / len(sources),
                "empty": covered == 0}

    report = metrics(global_intervals)
    per_role = {}
    for role, fields in merged_by_role.items():
        row = metrics(fields)
        row["item_count"] = item_counts[role]
        row["overlap_ratio"] = None if total_lengths[role] == 0 else 1 - row["indexed_characters"] / total_lengths[role]
        per_role[role] = row
    total = sum(total_lengths.values())
    copied = sum(row["indexed_characters"] for row in per_role.values())
    report.update({"protocol": "human-memory-coverage-v1", "per_role": per_role,
                   "all_empty": report["empty"],
                   "global_overlap_ratio": None if total == 0 else 1 - report["indexed_characters"] / total,
                   "cross_role_copy_factor": None if report["empty"] else copied / report["indexed_characters"]})
    duplicate_evidence = all(type(item.get("duplicate_routes_removed")) is int
                             and item["duplicate_routes_removed"] >= 0 for item in items)
    report["exact_duplicate_role_routes_removed"] = sum(item["duplicate_routes_removed"] for item in items) if duplicate_evidence else None
    report["unique_spans_after_validation"] = len({(item["source_id"], item["field"], item["start"], item["end"]) for item in items})
    report["role_span_count_after_validation"] = sum(item_counts.values())
    report["coverage_input_stage"] = "validated_materialized_items"
    uncovered = []
    for (source_id, field), length in lengths.items():
        cursor = 0
        for start, end in global_intervals.get((source_id, field), []):
            if cursor < start:
                uncovered.append({"source_id": source_id, "field": field, "start": cursor, "end": start})
            cursor = end
        if cursor < length:
            uncovered.append({"source_id": source_id, "field": field, "start": cursor, "end": length})
    report["uncovered"] = uncovered
    return report


def organize_source(source, candidate_path=None, *, require_bubblewrap=True,
                    allow_offline_fixture=False, timeout_seconds=10, verify_determinism=True):
    """Run one single-review organizer in isolated, capability-free child processes."""
    from agentreview.reviewer_runtime.sandbox import SandboxSession
    from agentreview.reviewer_runtime.toolkit import MemoryToolkit

    source = validate_source(source, allow_offline_fixture=allow_offline_fixture)
    path = SEED_PATH if candidate_path is None else Path(candidate_path)
    initial_identity = validate_organize_only_candidate(path)
    plans = []
    for _ in range(2 if verify_determinism else 1):
        toolkit = MemoryToolkit(max_llm_calls_per_operation=0)
        with toolkit.operation("human_organize", max_llm_calls=0, allowed_capabilities=set()):
            with SandboxSession(str(path), toolkit, require_bubblewrap=require_bubblewrap,
                                timeout_seconds=timeout_seconds) as sandbox:
                if sandbox.execution_identity["program_sha256"] != initial_identity["program_sha256"]:
                    raise HumanOrganizationError("Sandbox candidate identity changed between validation and execution")
                # No raw messages, scores, paper/evaluation metadata, receipt,
                # filesystem paths or hashes are exposed to candidate Python.
                try:
                    plan = sandbox.organize({"source_id": source["source_id"],
                                             "field_order": list(source["field_order"]),
                                             "fields": dict(source["fields"])})
                except TimeoutError as exc:
                    raise OrganizationDeadlineExceeded("Pure organizer execution exceeded its fixed deadline") from exc
        plans.append(validate_spans(source, plan, allow_offline_fixture=allow_offline_fixture))
    if len(plans) == 2 and plans[0] != plans[1]:
        raise HumanOrganizationError("Organization is not deterministic for the same frozen Review")
    if file_sha256(path) != initial_identity["program_sha256"]:
        raise HumanOrganizationError("Candidate source changed during organization")
    return plans[0]


def require_nonempty_memory(sources, items, *, fixed_baseline=False):
    report = coverage_report(sources, items)
    if report["all_empty"]:
        raise HumanOrganizationError("Five-role all-empty memory candidate is invalid; it is not a no-memory control")
    if fixed_baseline and report["character_coverage"] != 1:
        raise HumanOrganizationError("Fixed human organization must cover every admitted source character")
    return report
