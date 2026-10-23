"""The single human-original memory boundary; retired AI artifacts are rejected."""
from dataclasses import asdict, is_dataclass
from pathlib import Path

from .constants import ROLES
from .io import read_json

HUMAN_SEED = "human-rule-field-paragraph-v1"
SEED_NAMES = (HUMAN_SEED,)
BUILD_KINDS = SEED_NAMES


class LegacyMemoryRemovedError(ValueError):
    """An obsolete build cannot silently enter a human experiment."""


class MemoryProgramContractError(ValueError):
    failure_category = "candidate"


def seed_program_path(seed_name):
    if seed_name != HUMAN_SEED:
        raise LegacyMemoryRemovedError("Old memory seed removed; explicit human rule seed required")
    return Path(__file__).parent / "seeds" / "human_rule.py"


def build_memory_snapshot(*args, **kwargs):
    raise LegacyMemoryRemovedError("AI memory build removed; use build_human_memory with an admitted human corpus")


def _serializable(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return dict(value)
    raise TypeError("Expected a dataclass or dictionary")


def deterministic_query(program, paper, role):
    if role not in ROLES:
        raise ValueError("Unknown human reader role")
    return program.Query(query_text="\n".join(v for v in (paper.title.strip(), paper.abstract.strip()) if v),
                         reviewer_dimension=role)


def validate_memory_snapshot_artifact(value, *, path=None):
    if not isinstance(value, dict) or value.get("snapshot_protocol") != "human-role-memory-v2":
        raise LegacyMemoryRemovedError("Explicit human role snapshot required; old snapshots removed, no automatic migration")
    from .human_memory import validate_role_snapshot
    return validate_role_snapshot(value)


def retrieve_memory(*, paper, role, program_path, snapshot_path, embedding_client=None,
                    embedding_identity=None, completion_client=None, prepare_review_plan=False,
                    s2_retrieval_pool=None, s2_retrieval_pool_sha256="", require_bubblewrap=True,
                    memory_enabled=True, memory_runtime=None):
    if not isinstance(memory_runtime, dict) or memory_runtime.get("source_mode") != "human":
        raise LegacyMemoryRemovedError("Reading requires explicit human runtime; old/missing source modes removed")
    artifact = validate_memory_snapshot_artifact(read_json(snapshot_path), path=snapshot_path)
    if artifact["role"] != role:
        raise ValueError("Memory snapshot role mismatch")
    from .human_memory import retrieve_human_memory
    return retrieve_human_memory(paper=paper, role=role, program_path=program_path, artifact=artifact,
        embedding_client=embedding_client, embedding_identity=embedding_identity,
        prepare_review_plan=prepare_review_plan, s2_retrieval_pool=s2_retrieval_pool,
        s2_retrieval_pool_sha256=s2_retrieval_pool_sha256, require_bubblewrap=require_bubblewrap,
        memory_enabled=memory_enabled, memory_runtime=memory_runtime)
