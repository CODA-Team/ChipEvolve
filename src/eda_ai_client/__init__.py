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

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .facts import FactSession, verify_facts
from .inspections import StageSession, compile_inspection
from .preparation import prepare_evidence
from .questions import compile_question
from .schemas import TOOL_NAMES, TOOL_SCHEMAS

__all__ = [
    "StageSession",
    "compile_inspection",
    "prepare_evidence",
    "compile_question",
    "FactSession",
    "verify_facts",
    "EdaAiClient",
    "EdaAiError",
    "DEFAULT_DATA_URL",
    "TOOL_NAMES",
    "TOOL_SCHEMAS",
]
__version__ = "0.2.3.dev6"
