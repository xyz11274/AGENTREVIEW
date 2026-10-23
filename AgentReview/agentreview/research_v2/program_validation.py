"""Validate only human organization programs; never run AI induction or restore."""
from pathlib import Path
from .program_checks import program_capability_manifest
from .io import file_sha256


def _program_capabilities(program_path):
    from .human_organization import validate_organize_only_candidate
    validate_organize_only_candidate(program_path)
    manifest = program_capability_manifest(path=program_path)
    if manifest['program_sha256'] != file_sha256(program_path):
        raise ValueError('Program capability identity changed')
    return manifest


def validate_program(path, *, require_bubblewrap, memory_runtime=None, seed_kind=None):
    from .human_organization import validate_organize_only_candidate, HumanOrganizationError
    if not isinstance(memory_runtime, dict) or memory_runtime.get('source_mode') != 'human':
        raise ValueError('Program validation requires explicit human runtime; AI validation removed')
    if seed_kind not in {'human-rule-field-paragraph-v1', 'evolved', None}:
        raise ValueError('Old AI seed validation removed')
    try:
        validate_organize_only_candidate(Path(path))
    except HumanOrganizationError as exc:
        return [str(exc)]
    return []
