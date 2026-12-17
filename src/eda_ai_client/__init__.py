"""EDA-AI Data Interface client.

    from eda_ai_client import EdaAiClient

    with EdaAiClient(data_url="http://127.0.0.1:18924",
                     kernel_url="http://127.0.0.1:18700") as client:
        for design in client.list_designs()["data"]["designs"]:
            print(design["design_id"])
        summary = client.get_stage_summary("ibex-eda_ai_sprint_b1-route")
        print(summary["data"]["record_counts"])

The module imports nothing outside the standard library.  See CONTRACT.md for
the tool surface and for what each response field means.
"""

from importlib.metadata import version as _version

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .facts import FactSession, verify_facts
from .inspections import StageSession, compile_inspection
from .measurement_questions import prepare_measurements
from .path_questions import compile_path_question
from .power_budgets import compile_power_budgets, prepare_power_budgets
from .preparation import prepare_evidence
from .questions import compile_question
from .scan import scan_runs
from .schemas import TOOL_NAMES, TOOL_SCHEMAS
from .screen import compile_screen, screen_results, screen_text
from .sheet import compile_checklist, read_sheet
from .stored_path import StoredPath
from .task_contracts import task_outputs
from .timing import replay_timing, review_timing
from .timing_breakdown import explain_timing
from .timing_focus import compile_timing_focus, focus_timing
from .timing_question import compile_timing
from .timing_requests import compile_timing_requests
from .timing_review import timing_brief, timing_counts

__all__ = [
    "compile_timing",
    "compile_timing_focus",
    "compile_timing_requests",
    "focus_timing",
    "timing_counts",
    "timing_brief",
    "review_timing",
    "explain_timing",
    "replay_timing",
    "StageSession",
    "StoredPath",
    "compile_path_question",
    "scan_runs",
    "compile_checklist",
    "read_sheet",
    "task_outputs",
    "compile_screen",
    "compile_power_budgets",
    "prepare_power_budgets",
    "screen_results",
    "screen_text",
    "compile_inspection",
    "prepare_evidence",
    "prepare_measurements",
    "compile_question",
    "FactSession",
    "verify_facts",
    "EdaAiClient",
    "EdaAiError",
    "DEFAULT_DATA_URL",
    "TOOL_NAMES",
    "TOOL_SCHEMAS",
]
__version__ = _version("eda-ai-client")
