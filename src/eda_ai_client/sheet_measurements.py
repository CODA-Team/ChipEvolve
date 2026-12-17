"""Read stored observations once and re-evaluate only explicit predicates."""

from __future__ import annotations

import math
import operator
import re
from decimal import Decimal, localcontext

from .measurement_questions import _OP, _movement_predicate, _scope, compile_measurement
from .measurements import TIMING, TRANSITIONS, measure_fields, measure_terms

_COMPARE = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">=": operator.ge,
    ">": operator.gt,
}
_PS = re.compile(
    rf"({_OP}) *(负 *|-)?([0-9]{{1,12}}(?:\.[0-9]{{1,12}})?) *(?:ps|皮秒|picoseconds?)(?![a-z_])",
    re.I | re.ASCII,
)


def _ns(match):
    # Exact decimal shift, retaining the selector's 12-place precision limit.
    whole, _, fraction = match[3].partition(".")
    padded = whole.zfill(4)
    decimals = (padded[-3:] + fraction).rstrip("0")
    number = str(int(padded[:-3])) + ("." + decimals if decimals else "")
    return match[1] + " " + ("-" if match[2] else "") + number + " ns"


def _request(text):
    """Recognize a complete instruction about comparisons or about values."""
    for tests, pattern in (
        (
            True,
            r"(?:please )?(?:check|confirm|verify) (?:if|whether|that) (?:each|all) (?:of )?(?:the )?(?:following )?(?:comparisons?|conditions?) (?:are|is) (?:true|satisfied|correct)(?: (?:exactly )?as specified)?|"
            r"(?:are|do) all (?:(?:the )?following |these |the )?(?:tests|conditions|constraints|comparisons) (?:hold|holding|met|valid|satisfied|true)(?: with| where)?|"
            r"(?:请问)?(?:以下|下列|所有|这些)(?:测试条件|测试|条件|比较)(?:是否)?(?:都|均)?(?:满足|成立)吗?|"
            r"请?(?:检查|核对|确认)(?:一下)?(?:以下|下列)?(?:每个|每项|所有)?(?:条件|比较|比较项)(?:是否)?(?:都|均)?(?:成立|满足|正确|准确无误|准确)",
        ),
        (
            False,
            r"(?:please )?(?:get|give me|provide|show me|report) (?:the )?(?:following )?(?:numerical )?values?(?: (?:of|for))?|"
            r"请?(?:查询|获取|给出|列出|提供)(?:以下|下列)(?:数值|数据)",
        ),
    ):
        if m := re.fullmatch(
            rf"(?:{pattern})(?: *[：:？?] *| +)(.+)", text, re.I | re.ASCII
        ):
            return m[1], tests
    if m := re.fullmatch(
        r"(.+)[，,] *(?:这些|以上|上述)(?:测试)?条件是否(?:都|均)?(?:满足|成立)", text
    ):
        return m[1], True
    return text, None


def _framed(text, labels, current):
    """Apply a role-dependent instruction only to the confirmed current stage."""
    if not current:
        return text, None
    if m := re.fullmatch(
        r"(?i:does (?:the )?(?:active|current) (?:snapshot|stage)) ([a-zA-Z][a-zA-Z0-9_]*) "
        r"(?i:meet the (?:requirements|constraints|criteria|conditions) (?:of|where|that)) (.+)",
        text,
    ):
        if m[1] == current:
            try:
                subject, end, _ = _scope(m[2], labels, current)
            except ValueError:
                return text, None
            if subject == current and not end:
                return m[2], True
        return text, None
    try:
        start, end, rest = _scope(text, labels, current)
    except ValueError:
        return text, None
    if start != current or end or rest == text:
        return text, None
    if text.startswith("当前") and (
        chosen := re.fullmatch(r"已选(?:中)?[，,] *(.+)", rest)
    ):
        return _request(chosen[1])
    body, tests = _request(rest)
    if tests is not None:
        return body, tests
    return text, None


def _direction(tail):
    match = re.fullmatch(
        r"(?:did )?(?:the )?(instance|net|macro|standard cell) count (increase|decrease|increased|decreased|stay constant|remain unchanged)",
        tail,
        re.I | re.ASCII,
    )
    if match:
        field, movement = (v.lower() for v in match.groups())
        op = (
            ">"
            if movement.startswith("increase")
            else "<"
            if movement.startswith("decrease")
            else "="
        )
        return "delta_" + field.replace(" ", "_") + "_count" + op + "0"
    return _movement_predicate(tail.removesuffix("吗").replace("数量", "数"))


def compile_plan(question, labels, current, baseline):
    original = question.strip().rstrip("?？。")
    text, tests = _request(original)
    if tests is None:
        text, tests = _framed(original, labels, current)
    # Do not turn a Chinese statement of fact into an implicit request
    # for a verdict. An explicit equation or a question is unambiguous.
    if (
        tests is None
        and question.rstrip().endswith("。")
        and re.search(
            r"[数出量] *为 *-?[0-9]+(?:\.[0-9]+)? *(?:ns|ps|纳秒|皮秒)?$", text
        )
        and not re.search(r"是否|请|确认|核对|检查|等于|[?？<>=]", text)
    ):
        return None
    # Bare field names are an alternative for scripts. Do not mix two grammars.
    try:
        start, end, tail = _scope(text, labels, current)
        raw = _direction(tail) or tail
        fields = measure_fields(raw)
    except ValueError:
        # A scalar population count has one value. Leave any path or
        # object quantifier intact so it cannot change sample semantics.
        text = re.sub(
            r"(?<=数)是否(?:都|均)(?= *[大小等高低至不超少多<>=≤≥])", "是否", text
        )
        plan = compile_measurement(
            _PS.sub(_ns, text), labels, current=current, baseline=baseline
        )
        if not plan:
            return None
    else:
        if fields & TRANSITIONS and not end and baseline and start == current:
            start, end = baseline, current
        if bool(end) != bool(fields & TRANSITIONS):
            return None
        plan = dict(snapshot=start, task="measure", measures=raw)
        if end:
            plan["to"] = end
    if tests is not None and tests != bool(measure_terms(plan["measures"])[0][1]):
        return None
    return plan


def _domains(fields):
    if fields & TIMING:
        yield "timing_domain", "minimum slack in stored samples"
    if fields & {"max_fanout", "receiving_instance_count"}:
        yield "net_domain", "highest fanout SIGNAL net"
    if any(
        k.removeprefix("delta_") in ("min_slack_ns", "max_slack_ns") for k in fields
    ):
        yield "path_domain", "minimum stored slack across all groups per path_type"


def _bases(fields):
    return [k[6:] for k in sorted(fields) if k.startswith("delta_")]


def schema(plan):
    def obj(**props):
        return dict(type="object", properties=props, required=list(props))

    def quantity(key):
        return dict(type="number" if key.endswith(("_ns", "_percent")) else "integer")

    terms = measure_terms(plan["measures"])
    fields = dict.fromkeys(k for k, _, _ in terms)
    string = dict(type="string")
    flag = dict(type="boolean")
    props = dict(stage=string)
    if "to" in plan:
        props["from_stage"] = string
    if bases := _bases(fields):
        props["operands"] = obj(
            **{k: obj(**{"from": quantity(k), "to": quantity(k)}) for k in bases}
        )
    for key, _ in _domains(fields.keys()):
        props[key] = string
    if terms[0][1]:
        props["checks"] = dict(
            type="array",
            items=obj(
                field=string,
                observed=dict(type="number"),
                relation=string,
                threshold=string,
                matched=flag,
            ),
        )
        props["all_match"] = flag
    else:
        props["values"] = obj(**{k: quantity(k) for k in fields})
    return obj(**props)


def _validate(field, value):
    if field.endswith(("_ns", "_percent")):
        if type(value) in (int, float) and math.isfinite(value):
            return
    elif type(value) is int and (value >= 0 or field.startswith("delta_")):
        return
    raise ValueError("invalid observation")


def _verified(session, result, stages, fields):
    answer = result["answer"]
    values = answer["values"]
    proof = session.proof(result["receipt"])["data"]["proof"]
    origins = {
        v["snapshot"]["stage"] for k, v in proof.items() if k != "database_sha256"
    }
    if (
        answer["stage"] != stages[-1]
        or answer.get("from_stage") != (stages[0] if len(stages) == 2 else None)
        or origins != set(stages)
        or not isinstance(values, dict)
        or set(values) != fields
        or any(answer[key] != expected for key, expected in _domains(fields))
    ):
        raise ValueError("inconsistent observation scope")
    for field, value in values.items():
        _validate(field, value)
    for key in _bases(fields):
        pair = answer["operands"][key]
        a, b = pair["from"], pair["to"]
        _validate(key, a)
        _validate(key, b)
        with localcontext() as ctx:
            ctx.prec = 28
            diff = (
                b - a
                if type(a) is type(b) is int
                else float(Decimal(str(b)) - Decimal(str(a)))
            )
        if diff != values["delta_" + key] or b != values.get(key, b):
            raise ValueError("inconsistent change operands")
    return answer


def _project(answer, measures):
    terms = measure_terms(measures)
    fields = {k for k, _, _ in terms}
    out = dict(stage=answer["stage"], **dict(_domains(fields)))
    if fields & TRANSITIONS:
        out["from_stage"] = answer["from_stage"]
    if bases := _bases(fields):
        out["operands"] = {
            k: {side: answer["operands"][k][side] for side in ("from", "to")}
            for k in bases
        }
    values = answer["values"]
    if not terms[0][1]:
        return dict(out, values={k: values[k] for k, _, _ in terms})
    checks = [
        dict(
            field=k,
            observed=values[k],
            relation=op,
            threshold=n,
            matched=_COMPARE[op](Decimal(str(values[k])), Decimal(n)),
        )
        for k, op, n in terms
    ]
    return dict(out, checks=checks, all_match=all(c["matched"] for c in checks))


def _batches(group):
    """Keep each question in one proof. Pack supersets before their subsets."""
    batches = []
    for fields, entries in sorted(group.items(), key=lambda x: -len(x[0])):
        for combined, rows in batches:
            if len(fields | combined) <= 8:
                combined.update(fields)
                rows.extend(entries)
                break
        else:
            batches.append((set(fields), list(entries)))
    return batches


def _saved(session, scopes, stages, allowed):
    """Index only unfiltered observations with identical directed selectors."""
    origin = scopes[stages[0]]["snapshot_id"]
    bound = dict(task="measure")
    if len(stages) == 2:
        bound["to"] = scopes[stages[1]]["snapshot_id"]
    for (sid, selectors), packet in session.cached.items():
        if sid != origin or packet["status"] != "available":
            continue
        query = dict(selectors)
        measures = query.pop("measures", None)
        if query != bound or not measures:
            continue
        fields = frozenset(measures.split(","))
        if fields.issubset(allowed):
            yield fields, measures


def answers(session, scopes, items, plans, allowed, malformed):
    groups = {}
    for item, plan in zip(items, plans):
        if item.get("template") != "measure":
            continue
        stages = (plan["snapshot"],) + ((plan["to"],) if "to" in plan else ())
        if not all(k in scopes for k in stages):
            continue
        fields = frozenset(measure_fields(plan["measures"]))
        group = groups.setdefault(stages, {})
        group.setdefault(fields, []).append((item["id"], plan["measures"]))

    results = {}
    for stages, group in groups.items():
        query = dict(task="measure", snapshot=stages[0])
        if len(stages) == 2:
            query["to"] = stages[1]

        saved = list(_saved(session, scopes, stages, allowed))

        def read(fields, entries):
            try:
                candidates = sorted(
                    ((keys, raw) for keys, raw in saved if fields <= keys),
                    key=lambda pair: (len(pair[0]), pair[1]),
                )
                rows = {}
                for keys, raw in candidates or [(fields, ",".join(sorted(fields)))]:
                    result = session.inspect(dict(query, measures=raw))
                    if result["status"] != "available":
                        break
                    answer = _verified(session, result, stages, keys)
                    for key, measures in entries:
                        value = _project(answer, measures)
                        if key in rows and rows[key]["answer"] != value:
                            raise ValueError("conflicting observations")
                        rows.setdefault(key, dict(result, answer=value))
                else:
                    results.update(rows)
                    return
                # A partial union is never a verdict. Retry whole questions
                # only for missing evidence, never on a failed verification.
                if result["status"] in ("partial", "needs_evidence"):
                    narrower = {frozenset(measure_fields(m)) for _, m in entries}
                    for sub in sorted(narrower, key=sorted):
                        if sub != fields:
                            read(sub, group[sub])
                result.pop("answer", None)
            except malformed:
                result = dict(
                    status="needs_investigation",
                    reason="measurement verification failed",
                )
            for key, _ in entries:
                results.setdefault(key, result)

        for fields, entries in _batches(group):
            read(fields, entries)
    return results
