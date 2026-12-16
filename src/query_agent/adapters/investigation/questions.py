"""Bind a read to the already resolved scope roles, without another lookup."""

from urllib.parse import quote

from eda_ai_client import (
    compile_inspection,
    compile_question,
    prepare_evidence,
    prepare_measurements,
)
from eda_ai_client.measurements import measurement_domains, origin_domains
from eda_ai_client.stage_view import domains as stage_domains

from query_agent.domain.investigation import (
    FixedScope,
    OperationArgument,
    ReadOperation,
)


class StoredQuestions:
    def plan(self, question: str, scopes: list[FixedScope]) -> ReadOperation | None:
        return self._read(question, scopes, prepare=False)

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
            )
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
