"""The scoring launcher must preserve the configured virtualenv executable."""
import subprocess
import venv

import pytest

from agentreview.operations import study as launcher
from agentreview.research_v2.config import ModelConfig


def test_scoring_uses_the_configured_virtualenv_symlink(tmp_path, monkeypatch):
    from agentreview.research_v2 import development_coco

    environment = tmp_path / "scoring-environment"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(environment)
    python = environment / "bin/python"
    assert python.is_symlink()
    scoring = {"split": {}, "classify": {}, "python_executable": str(python),
               "coco_root": str(tmp_path), "bert_score_model_root": str(tmp_path),
               "hf_home": str(tmp_path), "timeout_seconds": 60, "max_stage_attempts": 1}

    class CapturedScoringInterpreter(Exception):
        pass

    def capture(**kwargs):
        executable = str(kwargs["python_executable"])
        prefix = subprocess.check_output(
            [executable, "-I", "-c", "import sys; print(sys.prefix)"], text=True).strip()
        assert executable == str(python)
        assert prefix == str(environment)
        raise CapturedScoringInterpreter

    monkeypatch.setattr(development_coco, "materialize_scoring_config", capture)
    with pytest.raises(CapturedScoringInterpreter):
        launcher.scoring_config({"scoring": scoring}, ModelConfig(), tmp_path / "unused.json")
