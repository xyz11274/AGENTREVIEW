"""Private host trust roots, never a candidate capability or serialized state."""
from dataclasses import dataclass, field
from pathlib import Path
import threading

from .human_review_source import VerifiedCorpus
from .human_memory_runtime import HostReadLedger
from .io import file_sha256, read_json, value_sha256


@dataclass
class HumanHostContext:
    corpus: VerifiedCorpus
    ledger: HostReadLedger
    snapshots: dict = field(default_factory=dict)


_CONTEXTS = {}
_LOCK = threading.RLock()


def create_human_context(*, corpus, run_root, protocol_sha256):
    if not isinstance(corpus, VerifiedCorpus):
        raise ValueError("Host context requires a fully verified immutable corpus")
    root = Path(run_root).absolute()
    key = value_sha256({"protocol": protocol_sha256, "root": str(root), "corpus": corpus['corpus_id']})
    context = HumanHostContext(corpus, HostReadLedger(root / "human-read-ledger"))
    with _LOCK:
        _CONTEXTS[key] = context
    return key


def get_human_context(key):
    with _LOCK:
        context = _CONTEXTS.get(key)
    if context is None:
        raise ValueError("Human invocation requires its live verified host context")
    return context


def authorize_role_snapshot(context_id, path, *, expected_sha256):
    """Called only with a host build output or a verified frozen-system binding."""
    from .human_memory import validate_role_snapshot, bound
    context = get_human_context(context_id)
    if file_sha256(path) != expected_sha256:
        raise ValueError("Human role artifact differs from its external frozen binding")
    artifact = validate_role_snapshot(read_json(path))
    if artifact.get('offline_fixture') or artifact['corpus_id'] != context.corpus['corpus_id']:
        raise ValueError("A formal host cannot authorize fixture/foreign corpus snapshots")
    bundle_id = read_json(bound(artifact['bundle']))['snapshot_id'] if artifact['memory_enabled'] else None
    with _LOCK:
        context.snapshots[artifact['snapshot_id']] = {
            'role_sha256': expected_sha256, 'artifact_identity':value_sha256(artifact), 'bundle_id': bundle_id,
            'program_sha256': artifact['program_sha256'], 'program_version': artifact['program_version'],
            'role': artifact['role']}
    return artifact
