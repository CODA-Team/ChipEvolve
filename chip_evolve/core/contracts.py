"""Immutable business values; wire dictionaries remain transport evidence."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, TypeAlias, cast

if TYPE_CHECKING:
    from chip_evolve.core.config import Deployment

JSONScalar: TypeAlias = None | bool | int | float | str
JSONValue: TypeAlias = JSONScalar | Mapping[str, "JSONValue"] | Sequence["JSONValue"]
JSONObject: TypeAlias = Mapping[str, JSONValue]
StrategyValue: TypeAlias = str | int | float | bool
StrategyPairs: TypeAlias = tuple[tuple[str, StrategyValue], ...]
SpecialistKind: TypeAlias = Literal["flow", "dpl", "goal", "eco"]
Capability: TypeAlias = Literal["orfs", "flow", "dpl", "goal", "eco"]
Operation: TypeAlias = Literal["evolve", "replay", "framework"]
FlowRecipe: TypeAlias = Literal["legacy", "source"]
ExecutionState: TypeAlias = Literal["succeeded", "failed", "timed_out"]
DeliveryState: TypeAlias = Literal["completed"]

_OPERATIONS: dict[Capability, tuple[Operation, ...]] = {
    "orfs": ("evolve", "replay"),
    "flow": ("evolve",),
    "dpl": ("evolve", "replay", "framework"),
    "goal": ("evolve", "replay"),
    "eco": ("evolve",),
}


class BusinessInputError(ValueError):
    """An input failure with a stable category and an exact field location."""

    def __init__(self, code: str, path: str, detail: str):
        self.code, self.path, self.detail = code, path, detail
        super().__init__(f"{code}: {path}: {detail}")


def require_operation(capability: Capability, operation: Operation) -> None:
    supported = _OPERATIONS[capability]
    if operation in supported:
        return
    detail = f"{capability} supports {', '.join(supported)}."
    if operation == "replay":
        detail += " Use validate to independently check a saved result."
    raise BusinessInputError("invalid_mode", "$.operation", detail)


@dataclass(frozen=True)
class FileRef:
    path: Path
    sha256: str


@dataclass(frozen=True)
class FinalMetrics:
    setup_tns: float
    setup_ws: float
    hold_tns: float
    power_w: float
    cell_area: float
    core_area: float
    die_area: float
    max_slew: int
    max_cap: int
    placement: int
    hold_ws: float | None = None
    fanout: int | None = None

    def quantities(self) -> tuple[float, ...]:
        return (
            self.setup_tns,
            self.setup_ws,
            self.hold_tns,
            self.power_w,
            self.cell_area,
            self.core_area,
            self.die_area,
        )


@dataclass(frozen=True)
class FinalConstraints:
    setup_tns_min: float
    hold_tns_min: float
    max_slew: int
    max_cap: int
    placement: int
    route_drc: int
    power_w: float
    cell_area: float
    core_area: float
    die_area: float


@dataclass(frozen=True)
class ObjectiveRef:
    origin: FileRef
    objective_id: str
    condition_id: str
    design_id: str
    constraints: FinalConstraints
    conditions: JSONObject

    @property
    def path(self) -> Path:
        return self.origin.path


@dataclass(frozen=True)
class PhysicalFiles:
    odb: Path | None = None
    sdc: Path | None = None
    v: Path | None = None
    def_path: Path | None = None
    spef: Path | None = None
    metrics: Path | None = None

    def require(self, name: str) -> Path:
        values = {
            "odb": self.odb,
            "sdc": self.sdc,
            "v": self.v,
            "def": self.def_path,
            "spef": self.spef,
            "metrics": self.metrics,
        }
        value = values.get(name)
        if value is None:
            raise BusinessInputError(
                "missing_field", "$.files." + name, "physical input required"
            )
        return value


@dataclass(frozen=True)
class RegisteredFileRef:
    producer_run_id: str
    artifact_id: str
    sha256: str
    local_path: Path | None = None


@dataclass(frozen=True)
class NativeEvidence:
    kind: str
    physical_stage: str | None
    route_drc: int | None
    iterations: int | None
    route_drc_evidence: RegisteredFileRef | None
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class MeasurementConditions:
    # Missing historical observations remain unknown; known fields are validated.
    corner: str | None
    clock_period_ns: float | None
    sdc_sha256: str | None
    library_sha256: tuple[str, ...] | None
    toolchain: JSONObject | None
    propagated_clock: bool | None
    parasitics: str | None
    units: Mapping[str, str] | None
    rcx_model: Mapping[str, str] | None = None


def _condition_fields(row: JSONValue) -> dict[str, JSONValue]:
    """Comparable observations in v1 receipts; absent historical fields stay absent."""
    if not isinstance(row, Mapping):
        raise BusinessInputError("invalid_type", "$.conditions", "object required")
    fields = {
        key: row[key]
        for key in (
            "objective_id",
            "condition_id",
            "corner",
            "clock_period_ns",
            "propagated_clock",
            "sdc_sha256",
            "rcx_model",
        )
        if key in row
    }
    if "library_sha256" in row:
        # Toolkits' condition identity is order-independent and retains duplicates.
        hashes = row["library_sha256"]
        if not isinstance(hashes, (list, tuple)) or not all(
            isinstance(h, str) for h in hashes
        ):
            raise BusinessInputError(
                "invalid_type",
                "$.conditions.library_sha256",
                "array of hashes required",
            )
        fields["library_sha256"] = tuple(sorted(cast(Sequence[str], hashes)))
    for group, keys in (
        ("units", ("time", "power", "area")),
        (
            "toolchain",
            (
                "image_sha256",
                "orfs_commit",
                "openroad_commit",
                "opensta_commit",
                "yosys_commit",
            ),
        ),
    ):
        if group in row:
            values = row[group]
            if not isinstance(values, Mapping):
                raise BusinessInputError(
                    "invalid_type", "$.conditions." + group, "object required"
                )
            for key in keys:
                if key in values:
                    fields[f"{group}.{key}"] = values[key]
    # 'parasitics' is descriptive prose in v1, with different producer/goal wording.
    return fields


def require_same_observations(left: JSONValue, right: JSONValue) -> None:
    """Reject contradictions where both sides actually report a comparable field."""
    expected = _condition_fields(right)
    for key, actual in _condition_fields(left).items():
        if key in expected and (
            actual != expected[key]
            or isinstance(actual, bool) != isinstance(expected[key], bool)
        ):
            raise BusinessInputError(
                "identity_mismatch",
                "$.conditions." + key,
                "conflicting measurement conditions",
            )


def measurement_observations(frame: JSONObject) -> JSONObject:
    """Combine original v1 condition declarations and the common producer's unit labels."""
    declared = frame.get("conditions", {})
    if not isinstance(declared, Mapping):
        raise BusinessInputError("invalid_type", "$.conditions", "object required")
    metrics = frame.get("metrics")
    if not isinstance(metrics, Mapping):
        return declared  # Metric validation owns missing/malformed measurements.
    original_units = declared.get("units", {})
    if not isinstance(original_units, Mapping):
        raise BusinessInputError(
            "invalid_type", "$.conditions.units", "object required"
        )
    units = dict(original_units)
    for key, expected, dimension, unit in (
        ("run__flow__platform__time_units", "1ns", "time", "ns"),
        ("run__flow__platform__power_units", "1W", "power", "W"),
        ("run__flow__platform__distance_units", "1um", "area", "um^2"),
    ):
        if key in metrics:
            if metrics[key] != expected:
                raise BusinessInputError(
                    "identity_mismatch",
                    "$.metrics." + key,
                    f"common measurement requires {expected}",
                )
            if dimension in units and units[dimension] != unit:
                raise BusinessInputError(
                    "identity_mismatch",
                    "$.conditions.units." + dimension,
                    "unit differs from native measurement",
                )
            units[dimension] = unit
    return {**declared, "units": units} if units else declared


def verify_observed_conditions(
    observed: JSONValue,
    goal_conditions: JSONObject,
    *,
    objective_id: str,
    condition_id: str,
) -> None:
    """Bind a result's wire observations to the frozen Toolkits objective."""
    expected = dict(
        goal_conditions, objective_id=objective_id, condition_id=condition_id
    )

    def bound_hash(binding: JSONValue, path: str) -> str:
        value = binding.get("sha256") if isinstance(binding, Mapping) else None
        if not isinstance(value, str):
            raise BusinessInputError("invalid_type", path + ".sha256", "hash required")
        return value

    if "sdc" in goal_conditions:
        expected["sdc_sha256"] = bound_hash(goal_conditions["sdc"], "$.conditions.sdc")
    if "libraries" in goal_conditions:
        libraries = goal_conditions["libraries"]
        if not isinstance(libraries, (tuple, list)):
            raise BusinessInputError(
                "invalid_type", "$.conditions.libraries", "array required"
            )
        expected["library_sha256"] = tuple(
            bound_hash(library, f"$.conditions.libraries[{i}]")
            for i, library in enumerate(libraries)
        )
    require_same_observations(observed, expected)


@dataclass(frozen=True)
class QualificationEvidence:
    producer_run_id: str | None
    input_odb_sha256: str | None
    routing_action: str | None
    route_drc_method: str | None
    route_drc: int | None
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class MeasuredResult:
    origin: FileRef
    design_id: str
    run_id: str
    objective: ObjectiveRef
    metrics: FinalMetrics
    route_drc: int
    conditions: MeasurementConditions
    wire: JSONObject = field(repr=False, compare=False)

    @property
    def objective_id(self) -> str:
        return self.objective.objective_id

    @property
    def condition_id(self) -> str:
        return self.objective.condition_id


@dataclass(frozen=True)
class ExportEvidence:
    view: str
    producer_run_id: str
    artifacts: tuple[RegisteredFileRef, ...]
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class PhysicalResult(MeasuredResult):
    files: PhysicalFiles
    physical_run_id: str | None
    snapshot_ids: Mapping[str, str]
    exports: Mapping[str, ExportEvidence]
    native_inputs: Path | None
    native_method: NativeEvidence | None
    qualification: QualificationEvidence | None


SingleResult: TypeAlias = MeasuredResult | PhysicalResult


@dataclass(frozen=True)
class CandidateRef:
    origin: FileRef
    result: SingleResult
    constraint_violations: tuple[str, ...]
    final_feasible: bool


@dataclass(frozen=True)
class CandidateCollection:
    origin: FileRef
    design_id: str
    objective_id: str
    condition_id: str
    candidates: tuple[CandidateRef, ...]
    execution_state: ExecutionState
    delivery_state: DeliveryState
    native_campaign: JSONObject | None
    wire: JSONObject = field(repr=False, compare=False)


RootResult: TypeAlias = SingleResult | CandidateCollection


@dataclass(frozen=True)
class ContextScope:
    design_id: str
    run_id: str
    snapshot_id: str
    revision_id: str | None = None
    stage: str | None = None


@dataclass(frozen=True)
class ConfirmedFact:
    text: str
    evidence_ids: tuple[str, ...]
    kind: str | None = None
    certainty: str | None = None


@dataclass(frozen=True)
class EvidenceScope:
    design_id: str
    run_id: str
    snapshot_id: str


@dataclass(frozen=True)
class EvidenceLocator:
    uri: str
    line_start: int | None
    line_end: int | None
    section: str | None


@dataclass(frozen=True)
class EvidencePointer:
    evidence_id: str
    scope: EvidenceScope
    locator: EvidenceLocator
    source_hash: str


@dataclass(frozen=True)
class DiagnosisContextRef:
    origin: FileRef
    context_id: str
    scope: ContextScope
    confirmed_facts: tuple[ConfirmedFact, ...]
    evidence: tuple[EvidencePointer, ...]
    wire: JSONObject = field(repr=False, compare=False)

    @property
    def path(self) -> Path:
        return self.origin.path


@dataclass(frozen=True)
class EcoInputs:
    odb: RegisteredFileRef
    sdc: RegisteredFileRef
    spef: RegisteredFileRef


@dataclass(frozen=True)
class GoalInputs:
    odb: RegisteredFileRef
    sdc: RegisteredFileRef
    v: RegisteredFileRef
    def_ref: RegisteredFileRef


@dataclass(frozen=True)
class DplInputs:
    flow_archive: RegisteredFileRef


@dataclass(frozen=True)
class RegisteredRecipeRef:
    origin: FileRef
    source_run_id: str
    source_result_sha256: str


@dataclass(frozen=True)
class FlowSourceInputs:
    source: FileRef
    recipe: RegisteredRecipeRef | None


@dataclass(frozen=True)
class FlowLegacyInputs:
    sdc: RegisteredFileRef


ProfessionalInputs: TypeAlias = (
    EcoInputs | GoalInputs | DplInputs | FlowSourceInputs | FlowLegacyInputs
)


@dataclass(frozen=True)
class Handoff:
    source_run_id: str
    design_id: str
    objective_id: str
    condition_id: str
    receiver: SpecialistKind
    inputs: ProfessionalInputs
    transformations: str
    acceptance: str
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class SearchBudget:
    seconds: int
    rounds: int
    candidates: int | None

    def __post_init__(self) -> None:
        for name, value in (
            ("seconds", self.seconds),
            ("rounds", self.rounds),
            ("candidates", self.candidates),
        ):
            if name == "candidates" and value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise BusinessInputError(
                    "invalid_budget", "$." + name, "positive integer required"
                )


@dataclass(frozen=True)
class QualifiedEnvironmentRef:
    origin: FileRef
    environment_id: str


_STRATEGY_SPECS: dict[SpecialistKind, dict[str, tuple[str, tuple[str, ...] | None]]] = {
    "flow": {
        "objective": ("choice", ("TNS_EVAL", "ecp", "wl", "combo")),
        "selection": ("choice", ("gwtw", "elitist")),
        "agentic": ("bool", None),
        "predictor": ("bool", None),
        "no_llm": ("bool", None),
        "fresh": ("bool", None),
        "num_kill": ("nonneg_int", None),
        "weight_wl": ("nonneg_float", None),
        "weight_ecp": ("nonneg_float", None),
        "max_concurrent_runs": ("pos_int", None),
        "seed": ("nonneg_int", None),
    },
    "dpl": {
        "start_kind": ("choice", ("framework", "diamond", "default_negotiation")),
        "max_parallel": ("pos_int", None),
        "runtime_multiplier": ("pos_float", None),
    },
    "goal": {
        "promotion_policy": ("choice", ("strict_evidence", "power_first")),
        "repository_graph": ("choice", ("on", "off")),
    },
    "eco": {
        "path_group": ("path_group", None),
        "drt_every_iter": ("bool", None),
    },
}


def _coerce_strategy_value(
    key: str, raw: str, kind: str, choices: tuple[str, ...] | None
) -> StrategyValue:
    path = f"$.strategy.{key}"
    if kind == "choice":
        assert choices is not None
        if raw not in choices:
            raise BusinessInputError(
                "invalid_strategy",
                path,
                f"expected one of {', '.join(choices)}",
            )
        return raw
    if kind == "bool":
        lowered = raw.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
        raise BusinessInputError("invalid_strategy", path, "boolean required")
    if kind in {"pos_int", "nonneg_int"}:
        try:
            value = int(raw)
        except ValueError as error:
            raise BusinessInputError(
                "invalid_strategy", path, "integer required"
            ) from error
        minimum = 1 if kind == "pos_int" else 0
        if value < minimum:
            raise BusinessInputError(
                "invalid_strategy",
                path,
                f"integer >= {minimum} required",
            )
        return value
    if kind in {"pos_float", "nonneg_float"}:
        try:
            value = float(raw)
        except ValueError as error:
            raise BusinessInputError(
                "invalid_strategy", path, "finite number required"
            ) from error
        if not math.isfinite(value) or (
            value <= 0 if kind == "pos_float" else value < 0
        ):
            detail = (
                "positive finite number required"
                if kind == "pos_float"
                else "nonnegative finite number required"
            )
            raise BusinessInputError("invalid_strategy", path, detail)
        return value
    return raw


def parse_strategy_items(capability: Capability, items: Sequence[str]) -> StrategyPairs:
    if not items:
        return ()
    if capability == "orfs":
        raise BusinessInputError(
            "invalid_mode",
            "$.strategy",
            "--strategy applies to specialist capabilities (flow, dpl, goal, eco) only",
        )
    specs = _STRATEGY_SPECS[capability]
    parsed: list[tuple[str, StrategyValue]] = []
    seen: set[str] = set()
    for item in items:
        if "=" not in item:
            raise BusinessInputError(
                "invalid_strategy",
                "$.strategy",
                f"expected KEY=VALUE, got {item!r}",
            )
        key, raw = item.split("=", 1)
        key = key.strip()
        if key not in specs:
            raise BusinessInputError(
                "invalid_strategy",
                f"$.strategy.{key or '<empty>'}",
                f"unsupported strategy key for {capability}; allowed: {', '.join(specs)}",
            )
        if key in seen:
            raise BusinessInputError(
                "invalid_strategy",
                f"$.strategy.{key}",
                "duplicate strategy key",
            )
        seen.add(key)
        kind, choices = specs[key]
        parsed.append((key, _coerce_strategy_value(key, raw, kind, choices)))
    return validate_strategy(capability, tuple(parsed))


def validate_strategy(capability: Capability, strategy: StrategyPairs) -> StrategyPairs:
    if not strategy:
        return ()
    if capability == "orfs":
        raise BusinessInputError(
            "invalid_mode",
            "$.strategy",
            "--strategy applies to specialist capabilities (flow, dpl, goal, eco) only",
        )
    specs = _STRATEGY_SPECS[capability]
    seen: set[str] = set()
    values: dict[str, StrategyValue] = {}
    for key, value in strategy:
        if key not in specs:
            raise BusinessInputError(
                "invalid_strategy",
                f"$.strategy.{key}",
                f"unsupported strategy key for {capability}; allowed: {', '.join(specs)}",
            )
        if key in seen:
            raise BusinessInputError(
                "invalid_strategy", f"$.strategy.{key}", "duplicate strategy key"
            )
        seen.add(key)
        kind, choices = specs[key]
        path = f"$.strategy.{key}"
        if kind == "choice":
            assert choices is not None
            if not isinstance(value, str) or value not in choices:
                raise BusinessInputError(
                    "invalid_strategy",
                    path,
                    f"expected one of {', '.join(choices)}",
                )
        elif kind == "bool":
            if not isinstance(value, bool):
                raise BusinessInputError("invalid_strategy", path, "boolean required")
        elif kind in {"pos_int", "nonneg_int"}:
            minimum = 1 if kind == "pos_int" else 0
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                raise BusinessInputError(
                    "invalid_strategy", path, f"integer >= {minimum} required"
                )
        elif kind in {"pos_float", "nonneg_float"}:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or (value <= 0 if kind == "pos_float" else value < 0)
            ):
                raise BusinessInputError(
                    "invalid_strategy",
                    path,
                    "positive finite number required"
                    if kind == "pos_float"
                    else "nonnegative finite number required",
                )
        elif kind == "path_group" and (
            not isinstance(value, str)
            or re.fullmatch(r"[A-Za-z0-9_./:-]+", value) is None
        ):
            raise BusinessInputError(
                "invalid_strategy", path, "path group must match [A-Za-z0-9_./:-]+"
            )
        values[key] = value
    if capability == "flow":
        if (
            values.get("predictor") is True
            and "objective" in values
            and values["objective"] != "TNS_EVAL"
        ):
            raise BusinessInputError(
                "invalid_strategy",
                "$.strategy.predictor",
                "predictor=true requires objective=TNS_EVAL",
            )
        if values.get("no_llm") is True and values.get("agentic") is False:
            raise BusinessInputError(
                "invalid_strategy",
                "$.strategy.no_llm",
                "no_llm=true requires agentic=true",
            )
        if (
            ("weight_wl" in values or "weight_ecp" in values)
            and "objective" in values
            and values["objective"] != "combo"
        ):
            raise BusinessInputError(
                "invalid_strategy",
                "$.strategy.objective",
                "weight_wl/weight_ecp require objective=combo",
            )
    return tuple(strategy)


@dataclass(frozen=True)
class SpecialistRequest:
    design: str
    key: str
    capability: SpecialistKind
    operation: Operation
    budget: SearchBudget
    code_source: Path | None = None
    flow_recipe: FlowRecipe = "legacy"
    environment: QualifiedEnvironmentRef | None = None
    strategy: StrategyPairs = ()

    def __post_init__(self) -> None:
        if self.capability not in {"flow", "dpl", "goal", "eco"}:
            raise BusinessInputError(
                "invalid_capability", "$.capability", "unknown specialist"
            )
        require_operation(self.capability, self.operation)
        if (
            self.capability in {"flow", "dpl", "goal"}
            and self.budget.candidates is None
        ):
            raise BusinessInputError(
                "invalid_budget", "$.candidates", "candidate count required"
            )
        if self.code_source and (
            self.capability not in {"dpl", "goal"} or self.operation != "replay"
        ):
            raise BusinessInputError(
                "invalid_mode", "$.code_source", "fixed source requires DPL/Goal replay"
            )
        if self.capability == "eco" and self.budget.candidates is not None:
            raise BusinessInputError(
                "invalid_budget", "$.candidates", "ECO has no candidate-count option"
            )
        if self.capability != "flow" and self.flow_recipe != "legacy":
            raise BusinessInputError(
                "invalid_mode", "$.flow_recipe", "source recipe is Flow only"
            )
        validate_strategy(self.capability, self.strategy)

    @property
    def seconds(self) -> int:
        return self.budget.seconds

    @property
    def rounds(self) -> int:
        return self.budget.rounds

    @property
    def candidates(self) -> int | None:
        return self.budget.candidates

    @property
    def strategy_overrides(self) -> dict[str, StrategyValue]:
        return dict(self.strategy)


@dataclass(frozen=True)
class NativeSessionRef:
    producer_run_id: str
    receipt: FileRef | None


@dataclass(frozen=True)
class SpecialistReply:
    capability: SpecialistKind
    output: RootResult
    outcome: Literal["delivered", "evidence_only"]
    native_session: NativeSessionRef | None = None


class SpecialistAdapter(Protocol):
    def __call__(
        self,
        deployment: Deployment,
        request: SpecialistRequest,
        experiment: Path,
        source: PhysicalResult,
        objective: ObjectiveRef,
        context: DiagnosisContextRef,
    ) -> SpecialistReply: ...


@dataclass(frozen=True)
class NativeCheckpoint:
    """Saved native stage input; it is deliberately not a measured Result."""

    origin: FileRef
    design_id: str
    producer_run_id: str
    objective_path: Path
    odb: Path
    input_hashes: Mapping[str, str]
    wire: JSONObject = field(repr=False, compare=False)


CodeCapability: TypeAlias = Literal["dpl", "goal"]
CandidateStatus: TypeAlias = Literal[
    "native_rejected",
    "already_delivered",
    "prepared",
    "pending",
    "delivery_failed",
    "completed",
]


@dataclass(frozen=True)
class NativeCampaignBinding:
    capability: CodeCapability
    design_id: str
    native_design: str
    experiment_id: str
    operations_root: Path
    platform: str | None = None
    case_id: str | None = None
    round_id: str | None = None


@dataclass(frozen=True)
class NativeCandidateEvidence:
    candidate_id: str
    native_record: FileRef
    native_verdict_record: FileRef | None
    checkpoint: FileRef | None
    eligible_for_common_measurement: bool
    native_artifact_problems: tuple[str, ...]
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class NativeCandidateExport:
    origin: FileRef
    binding: NativeCampaignBinding
    candidates: tuple[NativeCandidateEvidence, ...]
    wire: JSONObject = field(repr=False, compare=False)


@dataclass(frozen=True)
class VerifiedNativeProducer:
    producer_run_id: str
    checkpoint: FileRef
    registry_evidence: tuple[RegisteredFileRef, ...]
    verification: Literal["direct_artifact", "snapshot_member"]


@dataclass(frozen=True)
class CandidateDeliverySummary:
    inventory: FileRef
    additional_results: FileRef | None
    candidate_counts: Mapping[CandidateStatus, int]
    all_eligible_candidates_delivered: bool
    interpretation: str

    def to_wire(self) -> dict[str, JSONValue]:
        def ref(value: FileRef) -> dict[str, JSONValue]:
            return {"path": str(value.path), "sha256": value.sha256}

        counts: dict[str, JSONValue] = {
            key: value for key, value in self.candidate_counts.items()
        }
        return {
            "inventory": ref(self.inventory),
            "additional_results": ref(self.additional_results)
            if self.additional_results
            else None,
            "candidate_counts": counts,
            "all_eligible_candidates_delivered": self.all_eligible_candidates_delivered,
            "interpretation": self.interpretation,
        }
