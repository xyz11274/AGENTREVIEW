"""Explicit model configuration, workspace paths and private credential loading."""
from dataclasses import fields
import os
import re
from pathlib import Path
import shlex

from agentreview.research_v2.config import ModelConfig
from agentreview.research_v2.io import read_json
from agentreview.research_v2.paths import resolve_path, workspace_root


def executable_path(value):
    """Expand a configured executable without resolving virtualenv symlinks."""
    expanded = os.path.expandvars(str(value))
    if "$" in expanded:
        raise ValueError("Executable contains an unset environment variable")
    path = Path(expanded).expanduser()
    return (workspace_root() / path).absolute()


def load_runtime_config(path):
    """Expand explicit environment references in user deployment settings only.

    Frozen artifacts and raw source evidence continue to use read_json directly.
    Remote paths remain remote strings; this loader never resolves their values
    against the local filesystem.
    """
    document = read_json(resolve_path(path))
    if not isinstance(document, dict):
        raise ValueError("Runtime configuration requires a JSON object")
    variable = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")

    def expand(value):
        if isinstance(value, dict):
            return {key: expand(child) for key, child in value.items()}
        if isinstance(value, list):
            return [expand(child) for child in value]
        if isinstance(value, str):
            def replace(match):
                name = match.group(1) or match.group(2)
                if not os.environ.get(name):
                    raise ValueError("Runtime configuration requires environment variable " + name)
                return os.environ[name]
            return variable.sub(replace, value)
        return value

    return expand(document)


def load_model_config(path):
    """Load the whole chosen API contract without adopting dataclass defaults."""
    document = read_json(resolve_path(path))
    if not isinstance(document, dict):
        raise ValueError("Model configuration requires a JSON object")
    model = document.get("model") if isinstance(document.get("model"), dict) else document
    expected = {field.name for field in fields(ModelConfig)}
    if set(model) != expected:
        missing, unknown = sorted(expected - set(model)), sorted(set(model) - expected)
        raise ValueError(f"Model parameters must all be explicit; missing={missing}, unknown={unknown}")
    return ModelConfig(**model)


def load_credential(path, name):
    if os.environ.get(name):
        return
    if path is None:
        raise ValueError("Required API credential is unavailable")
    for line in resolve_path(path).read_text().splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:]
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            parts = shlex.split(value)
            if len(parts) != 1:
                raise ValueError("Credential must be one literal value, never shell code")
            os.environ[name] = parts[0]
            return
    raise ValueError("Required API credential is unavailable")
