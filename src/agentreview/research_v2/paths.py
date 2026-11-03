"""Resolve user-owned workspace paths without embedding workstation locations."""

from __future__ import annotations

import os
from pathlib import Path


def workspace_root() -> Path:
    return Path(os.environ.get("AGENTREVIEW_WORKSPACE", Path.cwd())).expanduser().resolve()


def resolve_path(value: str | Path, *, base: str | Path | None = None) -> Path:
    expanded = os.path.expandvars(str(value))
    if "$" in expanded:
        raise ValueError("Path contains an unset environment variable")
    path = Path(expanded).expanduser()
    return (Path(base) / path if base is not None else workspace_root() / path).resolve()


def system_path(*parts: str) -> Path:
    """Locate a platform filesystem facility; never encode a host mount point."""
    return Path(Path.cwd().anchor).joinpath(*parts)
