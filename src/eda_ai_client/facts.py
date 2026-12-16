"""A bounded read-only model tool. The host binds snapshots and retains proofs."""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from copy import deepcopy
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from . import grid, timing_regressions
from .measurements import TRANSITIONS, measure_fields

if TYPE_CHECKING:
    from .client import EdaAiClient

METRIC_NAMES = (
    "WS",
    "WNS",
    "TNS",
    "HOLD_WS",
    "HOLD_WNS",
    "HOLD_TNS",
    "SETUP_VIOLATIONS",
    "AREA",
    "POWER_TOTAL",
    "STDCELL_COUNT",
    "MACRO_COUNT",
    "STDCELL_AREA",
    "MACRO_AREA",
    "INSTANCE_COUNT",
)
METRICS = {"names", "corner", "scene"}
TIMING = {"corner", "check", "startpoint", "endpoint", "group", "limit"}
TASKS = {
    "measure": ({"measures", "to"}, {"measures"}),
    "stage_review": ({"to", "criteria"}, {"to"}),
    "timing_regressions": ({"to", "check", "limit", "coverage"}, {"to"}),
    "fanout_review": (set(), set()),
    "critical_review": ({"check", "group", "corner"}, {"check"}),
    "inventory_history": ({"via", "to"}, {"to"}),
    "hotspots": ({"layers", "limit"}, {"layers"}),
    "grid_rank": ({"layers", "limit"}, {"layers"}),
    "region_counts": ({"bbox_um"}, {"bbox_um"}),
    "region_macros": ({"bbox_um"}, {"bbox_um"}),
    "stage_facts": ({"sections"}, {"sections"}),
    "instance_links": ({"name", "limit", "via", "to"}, {"name"}),
    "macro_links": ({"name", "limit", "via", "to"}, {"name"}),
    "net_links": ({"name", "limit", "via", "to"}, {"name"}),
    "shared_links": (
        {"name", "with_instance", "limit", "via", "to"},
        {"name", "with_instance"},
    ),
    "pin_counts": ({"members"}, {"members"}),
    "receivers": ({"name", "limit"}, {"name"}),
    "largest": ({"limit"}, set()),
    "nearest": ({"limit", "name"}, {"name"}),
    "fanout": ({"limit"}, set()),
    "movement": ({"name", "to"}, {"name", "to"}),
    "turnover": ({"to"}, {"to"}),
    "path_trace": (
        {
            "check",
            "startpoint",
            "endpoint",
            "sections",
            "via",
            "to",
            "timing",
            "via_timing",
            "to_timing",
        },
        {"check", "startpoint", "endpoint"},
    ),
    "path_review": (
        {"physical", "check", "group", "corner", "startpoint", "endpoint"},
        {"check", "startpoint", "endpoint"},
    ),
    "path_history": (
        {"check", "group", "corner", "startpoint", "endpoint", "via", "to"},
        {"check", "startpoint", "endpoint", "to"},
    ),
    "net_history": ({"name", "via", "to"}, {"name", "to"}),
    "path_map": (
        {"physical", "check", "corner", "group", "startpoint", "endpoint"},
        set(),
    ),
    "peak_load": (
        {"physical", "check", "corner", "group", "startpoint", "endpoint"},
        {"startpoint", "endpoint"},
    ),
    "directed": ({"timing", "check", "endpoint"}, {"check", "endpoint"}),
    "metrics": (METRICS, {"names"}),
    "critical": (TIMING, set()),
    "profile": (TIMING, set()),
    "review": (
        {"to", "timing", "physical", "to_timing", "to_physical", "names", "check"},
        {"to", "timing", "physical", "to_timing", "to_physical"},
    ),
    "instance": ({"name"}, {"name"}),
    "net": ({"name", "limit"}, {"name"}),
    "inventory": (set(), set()),
    "pair": ({"name", "with_instance", "limit"}, {"name", "with_instance"}),
    "changes": ({"to", "limit"}, {"to"}),
    "compare": (METRICS | {"to"}, {"names", "to"}),
    "summary": (
        {"names", "timing", "physical", "corner", "check"},
        {"timing", "physical"},
    ),
}
SCOPES = ("via", "to", "physical", "timing", "via_timing", "to_timing", "to_physical")


def _bbox(value: Any) -> str:
    if isinstance(value, (list, tuple)) and all(type(x) in (float, int) for x in value):
        value = json.dumps(value, allow_nan=False, separators=(",", ":"))
    if not isinstance(value, str) or not re.fullmatch(
        r"\[ *-?[0-9]{1,10}(?:\.[0-9]{1,18})? *(?:, *-?[0-9]{1,10}(?:\.[0-9]{1,18})? *){3}\]",
        value,
    ):
        raise ValueError("bbox_um needs four decimal micron coordinates")
    edges = [Decimal(v) for v in value[1:-1].split(",")]
    if edges[0] >= edges[2] or edges[1] >= edges[3]:
        raise ValueError("bbox_um needs positive width and height")
    return value


def selectors(task: str, options: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(task, str) or task not in TASKS:
        raise ValueError("task must be one of " + ",".join(TASKS))
    allowed, required = TASKS[task]
    if set(options) - allowed or required - options.keys():
        raise ValueError(
            f"{task} requires {sorted(required)} and accepts {sorted(allowed)}"
        )
    if (
        task == "timing_regressions"
        and options.get("coverage", "negative") != "negative"
    ):
        raise ValueError("timing coverage must be negative")
    if task == "stage_facts":
        names = (
            options["sections"].split(",")
            if isinstance(options["sections"], str)
            else []
        )
        if (
            not names
            or len(set(names)) != len(names)
            or set(names) - {"inventory", "core", "clocks", "max", "min"}
        ):
            raise ValueError(
                "select distinct inventory, core, clocks, max, min sections"
            )
    if task.endswith("_links") and "via" in options and "to" not in options:
        raise ValueError("an intermediate stage requires a destination")
    if task == "path_trace":
        if (
            "via" in options
            and "to" not in options
            or any(k + "_timing" in options and k not in options for k in ("via", "to"))
        ):
            raise ValueError("expected an ordered trace and bound supplements")
        sections = options.get("sections", "timing")
        if (
            not isinstance(sections, str)
            or len(set(sections.split(","))) != len(sections.split(","))
            or set(sections.split(","))
            - {"timing", "pins", "peaks", "footprint", "increments"}
        ):
            raise ValueError("expected unique trace sections")
    query = {"task": task}
    for key, value in options.items():
        if key == "limit":
            if type(value) is int and 1 <= value <= 10:
                value = str(value)
            if value not in tuple(map(str, range(1, 11))):
                raise ValueError("limit must be an integer from 1 to 10")
        if key == "layers":
            grid.layers(value)
        if key == "measures":
            fields = measure_fields(value)
            if bool(fields & TRANSITIONS) != ("to" in options):
                raise ValueError("supply to exactly when measuring changes")
        if key == "criteria":
            if not isinstance(value, str):
                raise ValueError("expected stage review conditions")
            terms = value.split(",")
            if (
                len(terms) > 8
                or len(set(terms)) != len(terms)
                or any(
                    not re.fullmatch(
                        r"(?:(?:setup|hold)_slack_ns(?:<=|>=|<|>|=)-?[0-9]{1,12}(?:\.[0-9]{1,12})?|(?:added_count|removed_count|master_changed_count|max_fanout|receiving_instance_count)(?:<=|>=|<|>|=)[0-9]{1,12})",
                        term,
                    )
                    for term in terms
                )
            ):
                raise ValueError("invalid stage review conditions")
        if key == "bbox_um":
            value = _bbox(value)
        if key == "members" and isinstance(value, (list, tuple)):
            value = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        if key == "members":
            if not isinstance(value, str):
                raise ValueError("expected list of instance names")
            names_list = json.loads(value)
            if (
                not isinstance(names_list, list)
                or not 1 <= len(names_list) <= 10
                or not all(isinstance(n, str) and n.strip() for n in names_list)
                or len(names_list) != len(set(names_list))
            ):
                raise ValueError("expected 1..10 distinct instance names")
        if (
            key == "check"
            and value == "both"
            and task
            in {
                "critical_review",
                "path_review",
                "path_trace",
                "path_history",
                "peak_load",
                "path_map",
                "directed",
            }
        ):
            raise ValueError("select exactly one timing check")
        if key == "names":
            if isinstance(value, (tuple, list)) and all(
                isinstance(v, str) for v in value
            ):
                value = ",".join(value)
            names = value.split(",") if isinstance(value, str) else []
            if (
                not names
                or len(set(names)) != len(names)
                or set(names) - set(METRIC_NAMES)
            ):
                raise ValueError(
                    "use distinct canonical names from " + ",".join(METRIC_NAMES)
                )
        if key == "check" and value not in ("setup", "hold", "both"):
            raise ValueError("check must be setup, hold or both")
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a nonempty string")
        query[key] = value
    return query


def _verified_links(data, snapshot, query):
    if not query["task"].endswith("_links"):
        return True
    answer = data["answer"]
    if data["missing_fields"]:
        return not answer
    ids = [snapshot] + [query[k] for k in ("via", "to") if k in query]
    rows = answer["stages"] if len(ids) > 1 else [answer]
    if not isinstance(rows, list) or len(rows) != len(ids) or len(set(ids)) != len(ids):
        return False
    labels = set()
    for sid, row in zip(ids, rows):
        label = "links." + row["stage"]
        origin = data["proof"][label]["snapshot"]
        if (
            label in labels
            or origin["snapshot_id"] != sid
            or origin["stage"] != row["stage"]
            or any(
                origin[k] != data["scope"][k]
                for k in ("design_id", "revision_id", "run_id")
            )
            or any(
                re.sub(r"\\(?=[\[\]$])", "", query[k])
                != re.sub(r"\\(?=[\[\]$])", "", row[k])
                for k in ("name", "with_instance")
                if k in query
            )
        ):
            return False
        labels.add(label)
    return set(data["proof"]) - {"database_sha256"} == labels


def verify_facts(
    response: dict[str, Any],
    snapshot_id: str,
    query: Mapping[str, str],
    *,
    receipt: str | None = None,
) -> str:
    """Check the full packet against the request and optionally a prior receipt.

    Integrity and identity checks, not authentication of the upstream service.
    """
    from .client import EdaAiError

    try:
        data = response["data"]
        keys = (
            "version",
            "scope",
            "snapshot_id",
            "selectors",
            "answer",
            "missing_fields",
            "proof",
        )
        packet = {key: data[key] for key in keys}
        raw = json.dumps(
            packet,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            ensure_ascii=False,
        )
        actual = hashlib.sha256(raw.encode()).hexdigest()
        if (
            response["tool"] == "engineering_facts"
            and response["contract_version"] == "0.2"
            and data["version"] == 1
            and response["scope"]["snapshot_id"] == data["snapshot_id"] == snapshot_id
            and response["scope"] == data["scope"]
            and all(
                isinstance(entry, dict)
                and (
                    "same_conditions_as" not in entry
                    or "evaluation_conditions"
                    in data["proof"][entry["same_conditions_as"]]
                )
                and entry["snapshot"]["snapshot_id"]
                in {snapshot_id, *(query[key] for key in SCOPES if key in query)}
                for label, entry in data["proof"].items()
                if label != "database_sha256"
            )
            and data["selectors"] == query
            and _verified_links(data, snapshot_id, query)
            and grid.verified(data, query)
            and timing_regressions.verified(data, query)
            and actual == data["receipt"] == response["evidence"][0]["sha256"]
            and (receipt is None or actual == receipt)
            and isinstance(data["answer"], dict)
            and isinstance(data["proof"], dict)
            and isinstance(response["missing"], list)
            and response["missing"] == data["missing_fields"]
            and response["status"]
            == ("partial" if response["missing"] else "available")
            and (response["missing"] or (data["proof"] and data["answer"]))
        ):
            return actual
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    raise EdaAiError("engineering facts failed scope, status or receipt verification")


class FactSession:
    """One function tool. Only host-bound aliases can appear in model arguments."""

    def __init__(
        self, client: EdaAiClient, scopes: Mapping[str, str], *, capacity: int = 32
    ):
        if not scopes or any(
            not isinstance(s, str) or not s.strip()
            for pair in scopes.items()
            for s in pair
        ):
            raise ValueError("bind nonempty snapshot aliases")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be positive")
        self.client, self._scopes, self._capacity = client, dict(scopes), capacity
        self._identities: dict[str, dict[str, str]] = {}
        self._measured: dict[str, dict[str, Any]] = {}
        self._proofs: OrderedDict[str, str] = OrderedDict()

    @classmethod
    def from_results(
        cls,
        client: EdaAiClient,
        result: Mapping[str, Any],
        candidate: Mapping[str, Any] | None = None,
    ) -> FactSession:
        """Bind the explicit result snapshot_ids, never a run selected by recency."""
        from .questions import DOMAINS

        scopes = {}
        identities = {}
        for prefix, value in [("", result), ("candidate.", candidate)]:
            if prefix and value is None:
                continue
            ids = value.get("snapshot_ids") if isinstance(value, Mapping) else None
            if not isinstance(ids, Mapping) or not set(ids).intersection(DOMAINS):
                raise ValueError("expected result with snapshot_ids")
            for key, alias in DOMAINS.items():
                if key in ids:
                    scopes[prefix + alias] = ids[key]
                    identities[prefix + alias] = {
                        k: value[k] for k in ("design_id", "run_id") if k in value
                    }
        session = cls(client, scopes)
        for alias, identity in identities.items():
            sid = session._resolve(alias)
            if any(not isinstance(v, str) or not v.strip() for v in identity.values()):
                raise ValueError("expected nonempty design and run identities")
            if session._identities.setdefault(sid, identity) != identity:
                raise ValueError("snapshot bound to conflicting result identities")
        for prefix, frame in (("", result), ("candidate.", candidate)):
            alias = prefix + "metrics"
            if frame is not None and alias in scopes:
                fields = {
                    k: frame[k] for k in ("objective_id", "condition_id") if k in frame
                }
                if "conditions" in frame:
                    conditions = frame["conditions"]
                    fields["conditions"] = (
                        deepcopy(dict(conditions))
                        if isinstance(conditions, Mapping)
                        else None
                    )
                if "metrics" in frame:
                    from .screen import _FIELDS

                    metrics = frame["metrics"]
                    fields["metrics"] = (
                        {
                            key: metrics[key]
                            for key, _ in _FIELDS.values()
                            if key in metrics
                        }
                        if isinstance(metrics, Mapping)
                        else None
                    )
                session._measured[scopes[alias]] = fields
        return session

    def ask(self, question: str) -> dict[str, Any]:
        """One verified read for a complete request, no I/O on an uncertain parse."""
        plan = self._question(question)
        if "ppa_check" in plan:
            from .ppa_checks import checked

            row = self.call(plan["read"])
            return checked(
                plan["ppa_check"], row, self.proof(row["receipt"]), self._measured
            )
        if "task" not in plan:
            return plan
        return self._finish(plan, self.call(plan))

    def ask_many(
        self,
        questions: Iterable[str],
        *,
        saved: Mapping[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Plan complete questions under this binding and retain full source proofs.

        A supplied trusted mapping, even an empty one, forces offline reads only.
        """
        from .result_batch import read_questions

        return read_questions(self, questions, saved)

    def _question(self, question: str) -> dict[str, Any]:
        from .questions import DOMAINS, compile_question

        # Existing sessions often bind result["snapshot_ids"] directly.
        # Resolve either convention, never guess between conflicting aliases.
        baseline: dict[str, str] = {}
        candidate: dict[str, str] = {}
        ambiguous = False
        for prefix, bindings in (("", baseline), ("candidate.", candidate)):
            for exporter, domain in DOMAINS.items():
                keys = [
                    prefix + k for k in (domain, exporter) if prefix + k in self._scopes
                ]
                if keys:
                    bindings[domain] = keys[0]
                    if len(set(map(self._resolve, keys))) > 1:
                        ambiguous = True
        arguments = compile_question(question, baseline, candidate or None)
        if candidate and set(map(self._resolve, baseline.values())) & set(
            map(self._resolve, candidate.values())
        ):
            ambiguous = True
        if (
            not ambiguous
            and arguments is None
            and "metrics" in baseline
            and (not candidate or "metrics" in candidate)
        ):
            from .ppa_checks import parse

            check = parse(question, bool(candidate))
            if check is not None:
                read = dict(
                    snapshot=baseline["metrics"],
                    task="metrics",
                    names=",".join(check.names),
                )
                if candidate:
                    read.update(task="compare", to=candidate["metrics"])
                return dict(ppa_check=check, read=read)
        if ambiguous or arguments is None:
            return {
                "status": "needs_investigation",
                "reason": "request or scope is not unambiguous",
                "examples": ["compare WS and area", "candidate review"]
                if candidate
                else ["WNS是多少？", "worst hold path", "design summary"],
            }
        return arguments

    @staticmethod
    def _finish(arguments: Mapping[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        if (
            result["task"] == "pair"
            and result["answer"].get("examples_truncated")
            and arguments.get("limit") == "10"
        ):
            return dict(
                result, status="needs_investigation", reason="shared net list truncated"
            )
        return result

    def question_tool(self) -> dict[str, Any]:
        """For hosts that already have the verbatim question. Route with ask()."""
        return {
            "type": "function",
            "name": "ask_chip",
            "strict": True,
            "description": "Forward the complete EDA question unchanged. Return only available answers. Escalate other statuses.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
                "additionalProperties": False,
            },
        }

    def tool(self) -> dict[str, Any]:
        """Responses function definition. Other hosts can use parameters directly."""
        scope = {"type": "string", "enum": list(self._scopes)}
        properties = {
            k: {"type": "string"}
            for k in (
                "name",
                "with_instance",
                "criteria",
                "layers",
                "measures",
                "sections",
                "startpoint",
                "endpoint",
                "group",
                "corner",
                "scene",
            )
        }
        properties.update({k: scope for k in (*SCOPES, "snapshot")})
        properties.update(
            bbox_um={
                "type": "array",
                "items": {"type": "number"},
                "minItems": 4,
                "maxItems": 4,
            },
            members={
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 10,
            },
            task={"type": "string", "enum": list(TASKS)},
            names={
                "type": "array",
                "minItems": 1,
                "items": {"type": "string", "enum": list(METRIC_NAMES)},
            },
            check={"type": "string", "enum": ["setup", "hold", "both"]},
            limit={"type": "integer", "minimum": 1, "maximum": 10},
        )
        return {
            "type": "function",
            "name": "chip_facts",
            "strict": False,
            "description": "Read stored EDA facts. metrics needs names. critical ranks sampled paths with delay split (check defaults setup, limit 1 per check). profile adds peak reported slew/load. instance/net need name. pair adds with_instance for distance and shared SIGNAL nets. inventory counts. changes or compare (metrics with names) need to, candidate minus baseline. summary on metrics needs timing and physical aliases. review combines compare, worst paths and master changes with to, timing, physical, to_timing, to_physical. instance_links, macro_links, net_links take name. shared_links adds with_instance. All accept limit, to and optional via. pin_counts needs members. receivers, nearest need name. fanout, largest, nearest use limit. movement needs name and to, turnover needs to. path_map, peak_load (startpoint and endpoint) join physical. path_review takes check and exact endpoints. path_history adds to, optional via. path_trace takes check and exact endpoints, optional via/to and sections (timing,pins,peaks,footprint,increments). net_history takes name, to and optional via. directed needs endpoint, check and a timing supplement. measure takes comma-separated measures (names or comparisons), with to for changes. stage_review needs to for inventory, changes and destination worst paths and fanout. Optional criteria e.g. setup_slack_ns<0,max_fanout>=100 (all must match). timing_regressions needs to for paired slack changes (check defaults both, limit per check). critical_review needs check for the worst stored path. fanout_review joins the highest fanout SIGNAL net to its receivers. inventory_history needs to, optional via. grid_rank ranks overflow for comma-separated layers. hotspots adds overlapping cells and macro names. Both accept limit. stage_facts takes comma-separated sections inventory,core,clocks,max,min. region_macros adds macro names. region_counts needs bbox_um [left,bottom,right,top] with positive intersection. Respect missing fields and sample limits.",
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": ["task", "snapshot"],
                "additionalProperties": False,
            },
        }

    def _resolve(self, alias: str) -> str:
        if not isinstance(alias, str) or alias not in self._scopes:
            raise ValueError("unknown snapshot alias")
        return self._scopes[alias]

    def _bind_call(
        self, arguments: Mapping[str, Any]
    ) -> tuple[str, str, dict[str, str]]:
        options = dict(arguments)
        alias, task = options.pop("snapshot", None), options.pop("task", None)
        snapshot = self._resolve(alias)
        for key in SCOPES:
            if key in options:
                options[key] = self._resolve(options[key])
        return alias, snapshot, selectors(task, options)

    def call(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        alias, snapshot, query = self._bind_call(arguments)
        result = self.client.facts(snapshot, **query)
        return self._retain(alias, query["task"], result)

    def replay(self, packet: dict[str, Any], *, receipt: str) -> dict[str, Any]:
        """Verify and present a pinned saved packet without touching the network."""
        from .client import EdaAiError

        try:
            snapshot = packet["data"]["snapshot_id"]
            query = packet["data"]["selectors"]
            if not isinstance(query, dict) or not isinstance(receipt, str):
                raise ValueError
            options = dict(query)
            task = options.pop("task")
            normalized = selectors(task, options)
        except (KeyError, TypeError, ValueError) as error:
            raise EdaAiError("invalid saved fact request") from error
        bound = {sid: alias for alias, sid in self._scopes.items()}
        for sid in [snapshot] + [normalized[k] for k in SCOPES if k in normalized]:
            if not isinstance(sid, str) or sid not in bound:
                raise ValueError("saved request is outside bound snapshots")
        verify_facts(packet, snapshot, normalized, receipt=receipt)
        return self._retain(bound[snapshot], task, packet)

    def _retain(self, alias: str, task: str, result: dict[str, Any]) -> dict[str, Any]:
        data = result["data"]
        if self._identities:
            from .client import EdaAiError

            origins = [data["scope"]] + [
                v["snapshot"]
                for k, v in data["proof"].items()
                if k != "database_sha256"
            ]
            for origin in origins:
                expected = self._identities[origin["snapshot_id"]]
                if any(origin.get(k) != v for k, v in expected.items()):
                    raise EdaAiError("fact scope does not match result identity")
        self._proofs[data["receipt"]] = json.dumps(
            result, ensure_ascii=False, separators=(",", ":")
        )
        if len(self._proofs) > self._capacity:
            self._proofs.popitem(last=False)
        return {
            "snapshot": alias,
            "task": task,
            "status": result["status"],
            "missing": result["missing"],
            "answer": data["answer"],
            "receipt": data["receipt"],
        }

    def proof(self, receipt: str) -> dict[str, Any]:
        """Return a fresh copy of the retained response, without an HTTP request."""
        if receipt not in self._proofs:
            raise KeyError("receipt not retained in this session")
        return json.loads(self._proofs[receipt])
