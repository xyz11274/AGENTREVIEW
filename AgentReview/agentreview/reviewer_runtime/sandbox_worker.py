"""Bounded JSON worker for human organize and the frozen review-plan interface.

No candidate state, SQL, vector collections or deserialization commands exist.
The host validates the restricted organizer AST before launching this worker;
namespace/network isolation and OS limits are independent defense layers.
"""
import builtins
import dataclasses
import hashlib
import json
import os
import re
import resource
import sys
import types
from dataclasses import MISSING, fields

_WIRE_OUT = sys.stdout
sys.stdout = sys.stderr
_MAX_WIRE_CHARS = 16 * 1024 * 1024
_MAX_SPANS = 10000
_next_call_id = 0
_REVIEW_PLAN_FIELDS = {
    "protocol", "s2_disposition", "selected_s2_ids", "decision_label",
    "usage_instruction", "context_order", "review_strategy",
}
_REVIEW_PLAN_TEXT_LIMITS = {"decision_label": 128, "usage_instruction": 1500, "review_strategy": 2000}


def _apply_process_limits(memory_mb, cpu_seconds):
    memory_bytes = max(64, int(memory_mb)) * 1024 * 1024
    cpu_soft = max(1, int(cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_soft, cpu_soft + 1))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)


def _send(value):
    rendered = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(rendered) > _MAX_WIRE_CHARS:
        raise ValueError("sandbox wire output exceeds finite limit")
    _WIRE_OUT.write(rendered + "\n")
    _WIRE_OUT.flush()


def _receive():
    line = sys.stdin.readline(_MAX_WIRE_CHARS + 1)
    if not line:
        raise EOFError("sandbox parent closed the command channel")
    if len(line) > _MAX_WIRE_CHARS or not line.endswith("\n"):
        raise ValueError("sandbox command exceeds finite wire limit")
    return json.loads(line)


def _tool_call(name, *args, **kwargs):
    global _next_call_id
    _next_call_id += 1
    call_id = _next_call_id
    _send({"type": "tool_call", "id": call_id, "name": name, "args": args, "kwargs": kwargs})
    response = _receive()
    if response.get("type") != "tool_result" or response.get("id") != call_id:
        raise RuntimeError("invalid toolkit response")
    if not response.get("ok"):
        raise RuntimeError(response.get("error") or "tool capability failed")
    return response.get("value")


class ReviewPlanToolkit:
    def retrieve_current_s2(self, limit=5):
        return _tool_call("retrieve_current_s2", limit=limit)


def _bounded_review_plan(value):
    if not isinstance(value, dict) or set(value) != _REVIEW_PLAN_FIELDS:
        raise ValueError("plan_review() returned unexpected fields")
    ids = value.get("selected_s2_ids")
    if not isinstance(ids, list) or len(ids) > 5 or any(not isinstance(item, str) or not item or len(item) > 256 for item in ids):
        raise ValueError("plan_review() selected_s2_ids exceeds protocol bounds")
    for name, maximum in _REVIEW_PLAN_TEXT_LIMITS.items():
        if not isinstance(value.get(name), str) or len(value[name]) > maximum:
            raise ValueError("plan_review() text exceeds protocol bounds")
    order = value.get("context_order")
    if not isinstance(order, list) or len(order) != 3 or any(not isinstance(item, str) or len(item) > 16 for item in order):
        raise ValueError("plan_review() context_order exceeds protocol bounds")
    return value


def _minimal_source(value):
    if not isinstance(value, dict) or set(value) != {"source_id", "fields", "field_order"}:
        raise ValueError("organize source must contain only source_id, fields and field_order")
    source_id, body, order = value["source_id"], value["fields"], value["field_order"]
    if not isinstance(source_id, str) or not source_id or len(source_id) > 256:
        raise ValueError("organize source ID is invalid")
    if (not isinstance(body, dict) or not isinstance(order, list) or len(order) != len(set(order))
            or set(order) != set(body) or len(body) > 256
            or any(not isinstance(key, str) or len(key) > 256 or not isinstance(text, str) for key, text in body.items())):
        raise ValueError("organize fields/order exceed bounded source protocol")
    # The candidate has no writable alias for its input containers.
    return types.SimpleNamespace(source_id=source_id, fields=types.MappingProxyType(dict(body)), field_order=tuple(order))


def _bounded_span_plan(value):
    required = {"source_id", "field", "start", "end", "target_roles", "group", "order"}
    if not isinstance(value, list) or len(value) > _MAX_SPANS:
        raise ValueError("organize must return at most 10000 bounded span descriptors")
    for span in value:
        if not isinstance(span, dict) or set(span) != required:
            raise ValueError("organize span descriptor fields are invalid")
        for key, maximum in (("source_id", 256), ("field", 256), ("group", 64)):
            if not isinstance(span[key], str) or len(span[key]) > maximum:
                raise ValueError("organize span metadata exceeds bounded descriptor limit")
        if any(type(span[key]) is not int or abs(span[key]) > 2**63 - 1 for key in ("start", "end", "order")):
            raise ValueError("organize span coordinates exceed bounded integer limit")
        roles = span["target_roles"]
        if roles != "ALL" and (not isinstance(roles, list) or len(roles) > 5 or any(not isinstance(role, str) or len(role) > 8 for role in roles)):
            raise ValueError("organize span roles exceed bounded descriptor limit")
    if len(json.dumps(value, ensure_ascii=False)) > 2000000:
        raise ValueError("organize plan exceeds bounded JSON output limit")
    return value


_SAFE_MODULES = {
    "dataclasses": types.SimpleNamespace(dataclass=dataclasses.dataclass),
    "re": types.SimpleNamespace(**{name: getattr(re, name) for name in ("findall", "finditer", "fullmatch", "match", "search", "split", "escape")}),
}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in _SAFE_MODULES:
        raise ImportError("human program import is unavailable")
    return _SAFE_MODULES[name]


def _load_program(path):
    source = builtins.open(path, "r", encoding="utf-8").read(262145)
    if len(source.encode("utf-8")) > 262144:
        raise ValueError("human program exceeds finite source limit")
    code = builtins.compile(source, path, "exec")
    names = {
        "__build_class__", "object", "abs", "all", "any", "bool", "dict", "divmod",
        "enumerate", "float", "int", "isinstance", "len", "list", "max", "min",
        "range", "reversed", "round", "set", "slice", "sorted", "str", "sum",
        "tuple", "zip", "ValueError", "TypeError",
    }
    safe_builtins = {name: getattr(builtins, name) for name in names}
    safe_builtins["__import__"] = _safe_import
    module = types.ModuleType("candidate_human_program")
    module.__dict__["__builtins__"] = safe_builtins
    module.__dict__["__file__"] = "<isolated-human-program>"
    sys.modules[module.__name__] = module
    builtins.exec(code, module.__dict__)
    return module


def _schemas(program):
    def schema(dataclass_type):
        result = []
        for value in fields(dataclass_type):
            has_default = value.default is not MISSING
            has_factory = value.default_factory is not MISSING
            default = value.default if has_default else None
            if has_factory:
                default = value.default_factory()
            if default is not None and not isinstance(default, (str, int, float, bool, list, dict)):
                default = None
            result.append({"name": value.name, "type": getattr(value.type, "__name__", str(value.type)),
                           "has_default": has_default, "has_factory": has_factory, "default": default})
        return result
    return {"knowledge_item": schema(program.KnowledgeItem), "query": schema(program.Query),
            "instructions": {"knowledge_item": program.INSTRUCTION_KNOWLEDGE_ITEM,
                             "query": program.INSTRUCTION_QUERY,
                             "response": program.INSTRUCTION_RESPONSE,
                             "always_on": program.ALWAYS_ON_KNOWLEDGE}}


def _run(program_path):
    program = _load_program(program_path)
    knowledge_base = program.KnowledgeBase(None)
    review_plan_toolkit = ReviewPlanToolkit()
    _send({"type": "ready", "identity": {"executable": sys.executable, "cwd": os.getcwd(),
          "worker_file": __file__, "program_file": program.__file__,
          "program_sha256": hashlib.sha256(open(program_path, "rb").read()).hexdigest(),
          "sys_path": sys.path, "environment_names": sorted(os.environ)}})
    while True:
        command = _receive()
        command_id, name = command.get("id"), command.get("command")
        try:
            if name == "close":
                _send({"type": "result", "id": command_id, "ok": True, "value": None})
                return
            if name == "organize":
                value = _bounded_span_plan(knowledge_base.organize(_minimal_source(command.get("source"))))
            elif name == "plan_review":
                query = types.SimpleNamespace(**dict(command.get("query") or {}))
                value = _bounded_review_plan(program.plan_review(review_plan_toolkit, query, str(command.get("memory_context") or "")))
            elif name == "schemas":
                value = _schemas(program)
            else:
                raise ValueError("legacy or unsupported sandbox command is disabled")
            _send({"type": "result", "id": command_id, "ok": True, "value": value})
        except BaseException as exc:
            _send({"type": "result", "id": command_id, "ok": False,
                   "error": f"{type(exc).__name__}: {str(exc)[:500]}"})


if __name__ == "__main__":
    try:
        _apply_process_limits(sys.argv[2], sys.argv[3])
        _run(sys.argv[1])
    except BaseException as exc:
        _send({"type": "fatal", "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:500]}"})
        raise
