"""Opt-in access to the externally installed official CoCo source checkout."""
import os
from pathlib import Path
from unittest import SkipTest


def coco_checkout():
    configured = os.environ.get("AGENTREVIEW_COCO_ROOT", "").strip()
    if not configured:
        raise SkipTest("Set AGENTREVIEW_COCO_ROOT to run tests against official CoCo sources")
    root = Path(os.path.expandvars(configured)).expanduser().resolve()
    required = root / "src/evaluation/_4_evaluation.py"
    if not required.is_file():
        raise AssertionError("AGENTREVIEW_COCO_ROOT must identify the official CoCo source checkout")
    return root
