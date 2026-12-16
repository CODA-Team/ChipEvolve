"""Closed checks on measured final PPA. No model or service selects a verdict."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext

from .client import EdaAiError
from .screen import _COMPARISONS, _FIELDS, _METRICS, _OPS, _number

# Multipliers convert the question's unit into the native measurement unit.
# Keep case on SI symbols. MW and mW are different quantities.
_UNITS = {
    "W": {
        "W": "1",
        "watt": "1",
        "瓦": "1",
        "mW": "0.001",
        "milliwatt": "0.001",
        "毫瓦": "0.001",
        "uW": "0.000001",
        "µW": "0.000001",
        "μW": "0.000001",
        "microwatt": "0.000001",
        "微瓦": "0.000001",
    },
    "ns": {
        "ns": "1",
        "nanosecond": "1",
        "纳秒": "1",
        "ps": "0.001",
        "picosecond": "0.001",
        "皮秒": "0.001",
    },
    "um^2": {
        k: "1"
        for k in (
            "um^2",
            "um²",
            "µm²",
            "μm²",
            "µm^2",
            "μm^2",
            "平方微米",
            "square micron",
            "square micrometer",
        )
    },
}
_FIELDS_BY_NAME = {
    **_METRICS,
    "setup ws": "WS",
    "hold ws": "HOLD_WS",
    "setup tns": "TNS",
    "hold tns": "HOLD_TNS",
    "建立裕量": "WS",
    "保持裕量": "HOLD_WS",
    "setup裕量": "WS",
    "hold裕量": "HOLD_WS",
    "setup margin": "WS",
    "hold margin": "HOLD_WS",
    "signed setup slack": "WS",
    "signed hold slack": "HOLD_WS",
    "reported power": "POWER_TOTAL",
    "实例面积": "AREA",
    "单元实例面积": "AREA",
    "power consumption": "POWER_TOTAL",
    "total power consumption": "POWER_TOTAL",
    "cell instance area": "AREA",
}
_COMPARATORS = {
    **_COMPARISONS,
    **{op: op for op in _OPS},
    "≥": ">=",
    "≤": "<=",
    "at least": ">=",
    "at most": "<=",
    "exceed": ">",
    "exceeds": ">",
    "below": "<",
    "above": ">",
    "under": "<",
    "equal to": "=",
    "低于": "<",
    "高于": ">",
    "至少": ">=",
    "至多": "<=",
    "超过": ">",
    "不高于": "<=",
    "不大于": "<=",
    "不小于": ">=",
    "不能大于": "<=",
    "不能小于": ">=",
    "not larger than": "<=",
    "not smaller than": ">=",
    "no greater than": "<=",
    "no less than": ">=",
    "not higher than": "<=",
    "not lower than": ">=",
    "higher than": ">",
    "larger than": ">",
    "lower than": "<",
    "smaller than": "<",
}
_CHANGE = {
    "increase": ">",
    "increased": ">",
    "rise": ">",
    "rose": ">",
    "decrease": "<",
    "decreased": "<",
    "fall": "<",
    "fell": "<",
    "reduced": "<",
    "增加": ">",
    "上升": ">",
    "下降": "<",
    "降低": "<",
    "减少": "<",
    "降": "<",
    "升": ">",
    "不变": "=",
    "保持不变": "=",
    "unchanged": "=",
}
_BETTER = {
    "improve": ">",
    "improved": ">",
    "改善": ">",
    "变好": ">",
    "变差": "<",
    "没有变差": ">=",
    "不变差": ">=",
    "不恶化": ">=",
    "不比基线差": ">=",
    "no worse than baseline": ">=",
    "no worse than the baseline": ">=",
    "no worse": ">=",
}
_FLIP = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "="}
_FLAGS = re.I | re.ASCII


def _options(words):
    return "(?:" + "|".join(map(re.escape, sorted(words, key=len, reverse=True))) + ")"


_FIELD = _options(_FIELDS_BY_NAME)
_CMP = _options(_COMPARATORS)
_CANDIDATE = r"(?:candidate(?: run)?(?:'s)? |候选(?:方案|运行)?的? *)"
_BASELINE = r"(?:(?:the )?baseline(?: run)?(?:'s)?|base|(?:基线|基准)(?:方案|运行)?的?)"
_SUBJECT = re.compile(rf"(?:the )?{_CANDIDATE}", _FLAGS)
_REFERENCE = re.compile(rf"{_BASELINE}(?: *({_FIELD}))?", _FLAGS)
_CN_RELATIVE = re.compile(rf"比{_BASELINE}(?:更)?(多|少|高|低|大|小)", _FLAGS)
_HEAD = re.compile(
    rf"(?:({_CANDIDATE})|(delta_|Δ *))?({_FIELD}) *(变化量|的?损失)? *(?:是否|有没有|要(?= *(?:小于|大于|低于|高于|不超过|至少|至多)))? *(.*)",
    _FLAGS,
)
_NUM = re.compile(r"([-+]?[0-9]{1,20}(?:\.[0-9]{1,24})?) *(.*)", re.ASCII)
_COMPARISON = re.compile(rf"({_CMP}) *(.+)", _FLAGS)
_DIRECTION = re.compile(
    rf"(?:has |was )?({_options({**_CHANGE, **_BETTER})})(?:了)?(?: by)? *(.*)", _FLAGS
)


@dataclass(frozen=True)
class Term:
    field: str
    change: bool
    op: str
    limit: Decimal | str


def _slack_names(text):
    # Only replace a complete signed measurement name. Bare setup/hold,
    # clipped negative slack and slack on a particular path are different.
    def name(match):
        return "建立裕量" if match[1].lower() in ("setup", "建立") else "保持裕量"

    return re.sub(
        r"(?<!signed )(建立|保持|setup|hold)(?:时间)? *(?:的 *)?(?:裕量|松弛[量值]?|slack)",
        name,
        text,
        flags=_FLAGS,
    )


def _quantity(text, name):
    number = _NUM.fullmatch(text)
    if not number:
        return None
    value = Decimal(number[1])
    if not number[2] and not value:
        return value
    unit = number[2]
    factors = _UNITS[_FIELDS[name][1]]
    if unit not in factors and len(unit) > 3:
        unit = unit.lower().removesuffix("s")
    return value * Decimal(factors[unit]) if unit in factors else None


def _relative_measurement(text):
    """Convert explicit role differences and savings to existing operators.

    The only permitted elision is a matching baseline on a change. Never
    strip a trailing comparison from a candidate's absolute limit.
    """
    difference = re.fullmatch(
        rf"(?:候选(?:方案|运行)?减去?{_BASELINE}的?|candidate minus baseline )"
        rf"({_FIELD}) *(?:是否)? *({_CMP}) *(.+)",
        text,
        _FLAGS,
    )
    if difference:
        return f"delta_{difference[1]} {difference[2]} {difference[3]}"

    cn = re.fullmatch(
        rf"{_CANDIDATE}(?:相比|比){_BASELINE}(至少|超过)节省了? *(.+) *的({_FIELD})",
        text,
        _FLAGS,
    )
    if cn and _FIELDS_BY_NAME[cn[3].lower()] in ("POWER_TOTAL", "AREA"):
        return f"{cn[3]}下降{cn[1]}{cn[2].strip()}"
    en = re.fullmatch(
        rf"{_CANDIDATE}(?:save[ds]? (at least|more than) (.+) of ({_FIELD})"
        rf"|(?:achieve[ds]? )?(?:a )?({_FIELD}) reduction of (at least|more than) (.+))"
        rf" compared (?:to|with) {_BASELINE}",
        text,
        _FLAGS,
    )
    if en:
        metric = en[3] or en[4]
        if _FIELDS_BY_NAME[metric.lower()] in ("POWER_TOTAL", "AREA"):
            return f"{metric} decreased by {en[1] or en[5]} {en[2] or en[6]}"
    return text


def _term(
    text: str, paired: bool, question_verb: bool, shared_candidate: bool
) -> Term | None:
    text = re.sub(r"^the +", "", text.strip(), flags=_FLAGS)
    if paired:
        text = _relative_measurement(text)
    if paired and question_verb:
        # "candidate reduced area" and "area decreased" name the same
        # measurement direction. Do not drop adjectives or free-form tails.
        active = re.fullmatch(
            rf"(?:candidate |also )?(reduce[ds]?|increase[ds]?|improve[ds]?) (?:the )?({_FIELD})( by .+)?",
            text,
            _FLAGS,
        )
        if active:
            verb = active[1].lower().rstrip("ds")
            text = (
                active[2]
                + " "
                + ("decrease" if verb == "reduce" else verb)
                + (active[3] or "")
            )
    head = _HEAD.fullmatch(text)
    if not head:
        return None
    candidate, delta, field, suffix, rest = head.groups()
    name = _FIELDS_BY_NAME[field.lower()]
    if (candidate or delta or suffix) and not paired:
        return None
    if delta and suffix:
        return None
    relative = _CN_RELATIVE.fullmatch(rest)
    if relative and paired and not (delta or suffix):
        larger = relative[1] in ("多", "高", "大")
        return Term(name, True, ">" if larger else "<", Decimal(0))
    amount = re.fullmatch(
        r"(至少|超过) *(降低|减少|下降|上升|升|降|增加)了? *(.+)", rest
    )
    if amount:
        rest = amount[2] + amount[1] + amount[3]
    direction = _DIRECTION.fullmatch(rest)
    if direction and paired and not (delta or suffix):
        word = direction[1].lower()
        op = _CHANGE.get(word)
        if not op:
            op = _BETTER[word]
            if name in ("AREA", "POWER_TOTAL"):
                op = _FLIP[op]
        if not direction[2]:
            return Term(name, True, op, Decimal(0))
        threshold = re.fullmatch(
            r"(more than|at least|超过|至少) *(.+)", direction[2], _FLAGS
        )
        if not threshold or word not in _CHANGE or op == "=":
            return None
        value = _quantity(threshold[2], name)
        if value is None or value <= 0:
            return None
        if threshold[1].lower() in ("at least", "至少"):
            op += "="
        return Term(name, True, op, -value if op.startswith("<") else value)
    cmp = _COMPARISON.fullmatch(rest)
    if not cmp:
        return None
    op, other = _COMPARATORS[cmp[1].lower()], cmp[2]
    baseline = _REFERENCE.fullmatch(other)
    if baseline:
        if not paired or delta or suffix:
            return None
        if baseline[1] and _FIELDS_BY_NAME[baseline[1].lower()] != name:
            return None
        return Term(name, True, op, Decimal(0))
    # With two runs a limit without a role or explicit difference is ambiguous.
    if paired and not (candidate or shared_candidate or delta or suffix):
        return None
    value = _quantity(other, name)
    if value is None:
        if paired and (subject := _SUBJECT.match(other)):
            other = other[subject.end() :]
        rhs = _FIELDS_BY_NAME.get(other.lower())
        if rhs and not (delta or suffix) and _FIELDS[rhs][1] == _FIELDS[name][1]:
            return Term(name, False, op, rhs)
        return None
    if suffix and suffix.endswith("损失"):
        if (
            name not in ("WS", "HOLD_WS")
            or value < 0
            or op not in ("<", "<=")
            or (not value and op == "<")
        ):
            return None
        return Term(name, True, _FLIP[op], -value)
    return Term(name, bool(delta or suffix), op, value)


@dataclass(frozen=True)
class Check:
    mode: str
    terms: tuple[Term, ...]

    @property
    def names(self):
        fields = {t.field for t in self.terms}
        fields.update(t.limit for t in self.terms if isinstance(t.limit, str))
        return [k for k in _FIELDS if k in fields]


def _coordinated(text):
    """Expand one comparison with two explicit operands and a common baseline."""
    chinese = re.fullmatch(
        rf"(?:{_CANDIDATE})?({_FIELD}) *(和|与|或|或者) *({_FIELD}) *(?:是否)?(都)?"
        rf"(比{_BASELINE}更?[多大高少小低]|{_CMP} *{_BASELINE})",
        text,
        _FLAGS,
    )
    if chinese:
        first, join, second, both, relation = chinese.groups()
        either = join.startswith("或")
        if either == bool(both):
            return text
        return first + relation + ("或" if either else "且") + second + relation

    english = re.fullmatch(
        rf"(?:(both|either) )?(?:the )?({_FIELD}) (and|or) (?:the )?({_FIELD})"
        rf"(?: (?:of|for) (?:the )?candidate(?: run)?)? (?:(?:is|are) )?({_CMP} {_BASELINE})",
        text,
        _FLAGS,
    )
    if english:
        quantifier, first, join, second, relation = english.groups()
        if quantifier and (quantifier.lower() == "both") != (join.lower() == "and"):
            return text
        return f"{first} {relation} {join} {second} {relation}"
    return text


def parse(question: str, paired: bool) -> Check | None:
    """A complete conjunction or disjunction. No substring-based routing."""
    if (
        not isinstance(question, str)
        or len(question) > 512
        or not question.isprintable()
    ):
        return None
    text = re.sub(r" +", " ", question.strip()).rstrip("?？。.").strip()
    question_verb = re.match(r"^(?:did|does|has) ", text, _FLAGS) is not None
    text = re.sub(
        r"^(?:请问|请判断|判断|是否|(?:is|are|did|do|does|was|has) )",
        "",
        text,
        flags=_FLAGS,
    ).strip()
    text = text.removesuffix("吗").strip()
    if paired:
        text = re.sub(
            r"^(?:与基线相比[，,] *|compared (?:to|with) (?:the )?baseline, )",
            "",
            text,
            flags=_FLAGS,
        )
    margins = re.fullmatch(
        r"(?:both )?(setup|hold) and (setup|hold) (?:both )?(?:have |have a )?(positive|negative|nonnegative) (?:signed )?(?:slack|margins?)",
        text,
        _FLAGS,
    )
    if margins and not paired:
        op = {"positive": ">", "negative": "<", "nonnegative": ">="}[margins[3].lower()]
        text = f"{margins[1]} slack {op} 0 and {margins[2]} slack {op} 0"
    text = _slack_names(text)
    if paired:
        text = _coordinated(text)
    shared = re.fullmatch(
        rf"({_FIELD}) *(?:和|与) *({_FIELD}) *(?:是否)?都({_options(_CHANGE)})了?",
        text,
        _FLAGS,
    )
    if shared:
        text = shared[1] + shared[3] + "且" + shared[2] + shared[3]
    either = re.fullmatch(
        rf"either (?:the )?({_FIELD}) or (?:the )?({_FIELD}) ({_options(_CHANGE)})",
        text,
        _FLAGS,
    )
    if either:
        text = either[1] + " " + either[3] + " or " + either[2] + " " + either[3]
    parts = re.split(
        r"( and | or (?!equal to )|[,，]? *(?:同时|而且|并且|且)|或者|或)",
        text,
        flags=_FLAGS,
    )
    modes = {
        "any" if p.strip().lower() in ("or", "或者", "或") else "all"
        for p in parts[1::2]
    }
    if len(parts) > 15 or len(modes) > 1:
        return None
    # A leading, explicit subject covers coordinated predicates. Never infer
    # a candidate for "power fell and WS > 0", or retroactively from a tail.
    shared_candidate = paired and bool(
        re.match(rf"(?:the )?{_CANDIDATE}{_FIELD}", parts[0], _FLAGS)
    )
    terms = []
    with localcontext() as ctx:
        ctx.prec = 700
        for part in parts[::2]:
            term = _term(part, paired, question_verb, shared_candidate)
            if term is None or term in terms:
                return None
            terms.append(term)
    return Check(next(iter(modes), "all"), tuple(terms))


def _verify(check, row, data, expected):
    from .screen import verified_values

    answer = row["answer"]
    paired = row["task"] == "compare"
    origin = data["snapshot_id"]
    proof = data["proof"]
    prefix = "baseline." if paired else ""
    source = answer["baseline"] if paired else answer
    base, context = verified_values(
        proof, source, prefix, origin, check.names, expected=expected.get(origin)
    )
    if proof[prefix + check.names[0]]["snapshot"] != data["scope"]:
        raise EdaAiError("wrong source scope for measured check")
    if not paired:
        return [origin], base, None
    target = data["selectors"]["to"]
    candidate, other = verified_values(
        proof,
        answer["candidate"],
        "candidate.",
        target,
        check.names,
        expected=expected.get(target),
    )
    snapshot = proof["candidate." + check.names[0]]["snapshot"]
    delta = answer["candidate_minus_baseline"]
    if (
        context != other
        or origin == target
        or snapshot["design_id"] != data["scope"]["design_id"]
        or snapshot["run_id"] == data["scope"]["run_id"]
        or any(
            not _number(delta[k]) or delta[k] != candidate[k] - base[k]
            for k in check.names
        )
    ):
        raise EdaAiError("inconsistent measured comparison")
    return [origin, target], candidate, base


def _evaluate(check, values, base):
    """Use original decimal readings, never rounded or displayed deltas."""
    terms = []
    with localcontext() as ctx:
        ctx.prec = 700
        for t in check.terms:
            value = Decimal(str(values[t.field]))
            if t.change:
                value -= Decimal(str(base[t.field]))
            rhs = Decimal(str(values[t.limit])) if isinstance(t.limit, str) else t.limit
            item = dict(
                field=t.field,
                change=t.change,
                unit=_FIELDS[t.field][1],
                actual=format(value, "f"),
                op=t.op,
                limit=format(rhs, "f"),
                matched=_OPS[t.op](value, rhs),
            )
            if isinstance(t.limit, str):
                item["limit_field"] = t.limit
            terms.append(item)
    matched = (all if check.mode == "all" else any)(t["matched"] for t in terms)
    return dict(mode=check.mode, matched=matched, checks=terms)


def cohort_checks(questions, base, rows):
    """Evaluate independent conditions across a complete, already verified cohort."""
    for question in questions:
        check = parse(question, paired=True)
        if check is None:
            yield dict(question=question, status="needs_investigation")
            continue
        readings = [
            dict(run_id=r["run_id"], **_evaluate(check, r["values"], base))
            for r in rows
        ]
        yield dict(
            question=question,
            status="available",
            matches=[r["run_id"] for r in readings if r["matched"]],
            evaluations=readings,
        )


def checked(check: Check, row, packet, expected):
    """A derived answer cites a raw receipt. Recompute on each replay."""
    if row["status"] != "available":
        return {k: v for k, v in row.items() if k != "answer"}
    try:
        ids, values, base = _verify(check, row, packet["data"], expected)
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise EdaAiError("incomplete final measurement for condition") from e
    return dict(
        snapshot=row["snapshot"],
        task="ppa_check",
        status="available",
        answer=dict(
            **_evaluate(check, values, base),
            snapshot_ids=ids,
            measurements=row["answer"],
        ),
        missing=[],
        source_receipt=packet["data"]["receipt"],
        projection=row.get(
            "projection",
            dict(snapshot_id=ids[0], selectors=packet["data"]["selectors"]),
        ),
    )
