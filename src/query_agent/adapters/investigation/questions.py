"""Bind a read to the already resolved scope roles, without another lookup."""

from urllib.parse import quote

from eda_ai_client import compile_question, prepare_evidence

from query_agent.domain.investigation import (
    FixedScope,
    OperationArgument,
    ReadOperation,
)


class StoredQuestions:
    def plan(self, question: str, scopes: list[FixedScope]) -> ReadOperation | None:
        return self._read(question, scopes, prepare=False)

    def prepare(self, question: str, scopes: list[FixedScope]) -> ReadOperation | None:
        return self._read(question, scopes, prepare=True)

    def _read(
        self, question: str, scopes: list[FixedScope], *, prepare: bool
    ) -> ReadOperation | None:
        bindings: dict[str, dict[str, str]] = {}
        identities: dict[str, tuple[str, str]] = {}
        for scope in scopes:
            role = scope.role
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
        sid = args.pop("snapshot")
        return ReadOperation(
            path="/snapshots/" + quote(sid, safe="") + "/facts",
            arguments=[OperationArgument(name=k, value=v) for k, v in args.items()],
            purpose=question,
        )
