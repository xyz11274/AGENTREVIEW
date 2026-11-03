"""Process identity helpers shared by study execution and monitoring."""
from agentreview.research_v2.paths import system_path


def process_start_ticks(pid):
    try:
        return (system_path("proc", str(int(pid)), "stat").read_text()
                .rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, TypeError):
        return None


def effective_status(value):
    result = dict(value)
    if result.get("status") == "running":
        result["recorded_status"] = "running"
        ticks = process_start_ticks(result.get("pid"))
        expected = result.get("process_start_ticks")
        if ticks is None or (expected is not None and ticks != expected):
            result.update(status="interrupted", reason="Recorded worker has exited; durable history retained")
    return result
