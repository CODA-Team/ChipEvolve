"""Bind a read to the already resolved scope roles, without another lookup."""

import hashlib
from typing import Any, cast
from urllib.parse import quote

from eda_ai_client import (
    EdaAiClient,
    FactSession,
    compile_inspection,
    compile_question,
    prepare_evidence,
    prepare_measurements,
)
from eda_ai_client.measurements import measurement_domains, origin_domains
from eda_ai_client.ppa_checks import parse
from eda_ai_client.stage_view import domains as stage_domains

from query_agent.domain.evidence import Evidence, JsonValue, evidence_bytes
from query_agent.domain.investigation import (
    FixedScope,
    OperationArgument,
    ReadOperation,
)


def _condition_read(question: str, scopes: list[FixedScope]) -> dict[str, str] | None:
    """Only one final measurement per original result, in explicit role order."""
    roles = {s.role for s in scopes}
    if roles == {"subject"}:
        order = ["subject"]
    elif roles == {"baseline", "candidate"}:
        order = ["baseline", "candidate"]
    else:
        return None
    if (
        any(s.parent_snapshot_id is not None for s in scopes)
        or len({s.design_id for s in scopes}) != 1
        or len({s.run_id for s in scopes}) != len(order)
        or len({s.snapshot_id for s in scopes}) != len(scopes)
    ):
        return None
    metrics: list[str] = []
    for role in order:
        group = [s for s in scopes if s.role == role]
        sources = [s for s in group if "metrics" in s.fact_domains]
        if (
            len({(s.run_id, s.revision_id) for s in group}) != 1
            or len(sources) != 1
            or sources[0].stage != "finish"
        ):
            return None
        metrics.append(sources[0].snapshot_id)
    check = parse(question, len(metrics) == 2)
    if check is None:
        return None
    args = dict(snapshot=metrics[0], task="metrics", names=",".join(check.names))
    if len(metrics) == 2:
        args.update(task="compare", to=metrics[1])
    return args


class StoredQuestions:
    def plan(self, question: str, scopes: list[FixedScope]) -> ReadOperation | None:
        return self._read(question, scopes, prepare=False)

    def condition(
        self, question: str, scopes: list[FixedScope], item: Evidence
    ) -> dict[str, JsonValue] | None:
        args = _condition_read(question, scopes)
        if args is None:
            return None
        source = args.pop("snapshot")
        ids = [source] + ([args["to"]] if "to" in args else [])
        by_id = {s.snapshot_id: s for s in scopes}
        packet = cast(dict[str, Any], item.content)
        data = packet["data"]
        if (
            item.provenance.provider != "data-interface"
            or hashlib.sha256(evidence_bytes(packet)).hexdigest()
            != item.provenance.source_hash
            or item.scope.snapshot_id != source
            or data["snapshot_id"] != source
            or data["selectors"] != args
        ):
            raise ValueError("Condition evidence differs from its planned read")
        frames = [
            dict(
                design_id=by_id[sid].design_id,
                run_id=by_id[sid].run_id,
                snapshot_ids={"orfs": sid},
            )
            for sid in ids
        ]
        session = FactSession.from_results(
            EdaAiClient(), frames[0], frames[1] if len(frames) == 2 else None
        )
        receipt = data["receipt"]
        result = session.ask_many([question], saved={receipt: packet})["results"][
            question
        ]
        if (
            result["status"] != "available"
            or result["task"] != "ppa_check"
            or result["source_receipt"] != receipt
            or result["answer"]["snapshot_ids"] != ids
        ):
            raise ValueError("No complete verified measurement for condition")
        return cast(dict[str, JsonValue], result["answer"])

    def review(self, scopes: list[FixedScope]) -> ReadOperation | None:
        """One standard result per role, with the original three domains."""
        grouped: dict[str, set[str]] = {}
        for scope in scopes:
            if scope.parent_snapshot_id is not None:
                return None
            grouped.setdefault(scope.role, set()).update(scope.fact_domains)
        if any(v != {"physical", "timing", "metrics"} for v in grouped.values()):
            return None
        if set(grouped) == {"subject"}:
            question = "design summary"
        elif (
            set(grouped) == {"baseline", "candidate"}
            and len({s.run_id for s in scopes}) == 2
        ):
            question = "candidate review"
        else:
            return None
        # plan() rejects repeated domains and mixed revisions within a role.
        return self.plan(question, scopes)

    def prepare(self, question: str, scopes: list[FixedScope]) -> ReadOperation | None:
        return self._read(question, scopes, prepare=True)

    def _read(
        self, question: str, scopes: list[FixedScope], *, prepare: bool
    ) -> ReadOperation | None:
        to_compare = {s.role: s.stage for s in scopes}
        selected = (
            len(scopes) == 2 and set(to_compare) == {"candidate", "baseline"}
        ) or (len(scopes) == 1 and "candidate" in to_compare)
        if scopes and (
            selected or (not prepare and all(s.role == "subject" for s in scopes))
        ):
            stages = {s.stage: s.snapshot_id for s in scopes}
            identities_by_stage = {
                (s.design_id, s.revision_id, s.run_id) for s in scopes
            }
            if len(identities_by_stage) == 1 and len(stages) == len(scopes):
                compile_read = prepare_measurements if prepare else compile_inspection
                inspection = compile_read(
                    question,
                    stages,
                    current=to_compare.get("candidate"),
                    baseline=to_compare.get("baseline"),
                )
                if prepare and not inspection:
                    target_scope = next(s for s in scopes if s.role == "candidate")
                    proposal = prepare_evidence(
                        question,
                        dict.fromkeys(
                            target_scope.fact_domains, target_scope.snapshot_id
                        ),
                        stage=target_scope.stage,
                    )
                    return self._operation(question, proposal) if proposal else None
                if inspection:
                    target = inspection.get("to", inspection["snapshot"])
                    if selected and target != stages[to_compare["candidate"]]:
                        return None
                    required = {"physical"}
                    if inspection["task"] == "stage_facts":
                        required = stage_domains(inspection["sections"])
                    if inspection["task"] in (
                        "critical_review",
                        "path_review",
                        "path_trace",
                        "path_map",
                        "peak_load",
                    ):
                        required.add("timing")
                    if inspection["task"] == "path_history":
                        required = {"timing"}
                    if inspection["task"] == "measure":
                        domains = measurement_domains(inspection["measures"])
                        required = origin_domains(inspection["measures"])
                        if any(
                            not (
                                domains if s.snapshot_id == target else required
                            ).issubset(s.fact_domains)
                            for s in scopes
                            if s.snapshot_id in (target, inspection["snapshot"])
                        ):
                            return None
                        return self._operation(question, inspection)
                    if inspection["task"] == "directed" or any(
                        not required.issubset(s.fact_domains)
                        or (
                            inspection["task"] == "stage_review"
                            and s.snapshot_id == inspection["to"]
                            and "timing" not in s.fact_domains
                        )
                        for s in scopes
                        if s.snapshot_id
                        in (
                            inspection["snapshot"],
                            inspection.get("to"),
                            inspection.get("via"),
                        )
                    ):
                        return None
                    return self._operation(question, inspection)
        if prepare and selected:
            return None
        bindings: dict[str, dict[str, str]] = {}
        identities: dict[str, tuple[str, str]] = {}
        for scope in scopes:
            role = "subject" if len(scopes) == 1 and selected else scope.role
            if role == "supplement" or not scope.fact_domains:
                return None
            identity = (scope.run_id, scope.revision_id)
            if identities.setdefault(role, identity) != identity:
                return None
            by_domain = bindings.setdefault(role, {})
            for domain in scope.fact_domains:
                if domain in by_domain:
                    return None
                by_domain[domain] = scope.snapshot_id
        if set(bindings) not in ({"subject"}, {"baseline", "candidate"}):
            return None
        if prepare:
            if "subject" not in bindings:
                return None
            # A physical snapshot may be called finish while an independent
            # STA export of that same run declares its stage as timing.
            proposals = [
                suggestion
                for scope in scopes
                if (
                    suggestion := prepare_evidence(
                        question,
                        dict.fromkeys(scope.fact_domains, scope.snapshot_id),
                        stage=scope.stage,
                    )
                )
            ]
            if len(proposals) != 1:
                return None
            args = proposals[0]
        else:
            args = compile_question(
                question,
                bindings.get("subject") or bindings["baseline"],
                bindings.get("candidate"),
            ) or _condition_read(question, scopes)
        if not args:
            return None
        return self._operation(question, args)

    @staticmethod
    def _operation(question: str, args: dict[str, str]) -> ReadOperation:
        sid = args.pop("snapshot")
        return ReadOperation(
            path="/snapshots/" + quote(sid, safe="") + "/facts",
            arguments=[OperationArgument(name=k, value=v) for k, v in args.items()],
            purpose=question,
        )
