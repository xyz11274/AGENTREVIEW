"""Production script entrypoints must work without pytest's import-path setup."""
import ast
import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]


def standalone_scripts():
    for path in sorted((REPO / "deployment").rglob("*.py")):
        if path.name.startswith("test_") or "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(node, ast.If)
               and ast.unparse(node.test) == "__name__ == '__main__'"
               for node in tree.body):
            yield path.relative_to(REPO).as_posix()


def isolated_environment():
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    return environment


@pytest.mark.parametrize("script", list(standalone_scripts()))
def test_standalone_cli_help_without_pythonpath(script, tmp_path):
    result = subprocess.run(
        [sys.executable, "-s", "-B", str(REPO / script), "--help"],
        cwd=tmp_path, env=isolated_environment(), capture_output=True, text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usage:" in result.stdout.lower()


@pytest.mark.parametrize("script", [
    "deployment/embedding_service_0930.py",
    "deployment/remote_1030/embedding_service.py",
])
def test_embedding_entrypoint_bootstraps_deferred_core_imports(script, tmp_path):
    # These services import the encoder after argument parsing. Merely asking
    # for --help would miss a deployment-path failure during actual startup.
    probe = "\n".join([
        "import pathlib, runpy, sys",
        "runpy.run_path(sys.argv[1], run_name='deployment_import_probe')",
        "import agentreview, memory_evolution",
        "root = pathlib.Path(sys.argv[2]).resolve()",
        "assert pathlib.Path(agentreview.__file__).resolve().is_relative_to(root)",
        "assert pathlib.Path(memory_evolution.__file__).resolve().is_relative_to(root)",
    ])
    result = subprocess.run(
        [sys.executable, "-s", "-B", "-c", probe, str(REPO / script), str(REPO / "AgentReview")],
        cwd=tmp_path, env=isolated_environment(), capture_output=True, text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
