"""Read complete loss limits inside an already chosen power tradeoff policy."""

from __future__ import annotations

import re

from .tradeoffs import loss_budgets

_WORDS = {
    "none": "0",
    "no slack loss": "0",
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "half": "0.5",
    "半": "0.5",
    "不退让": "0",
}
_DIGITS = "零一二三四五六七八九"
_UNIT = r"(?:ps|picoseconds?|皮秒)"
_NUMBER = re.compile(
    rf"(?P<value>[0-9]{{1,20}}(?:\.[0-9]{{1,24}})?|[{_DIGITS}](?:点[{_DIGITS}]{{1,24}})?|"
    + "|".join(map(re.escape, _WORDS))
    + rf") *(?P<unit>{_UNIT})?",
    re.ASCII,
)
_SEPARATOR = re.compile(
    r" *(?:[,，、](?: +(?:then|and))?| +(?:and|versus|vs\.?|then|with) +(?:a )?|和|与|及) *",
    re.ASCII,
)
_LOSS = r"(?:(?:setup and hold |worst[- ]?)?slack )?loss"
_BUDGET = rf"(?:{_LOSS} )?(?:budgets?|limits?|allowances?)"
_PREFIX = re.compile(
    r"^(?:(?:please |(?:can|could|would) (?:you|we) (?:please )?|let's )?"
    r"(?:(?:try|check|compare|set|use|test|evaluate|run|look at|consider|start with|at|for|allow) +)?"
    rf"(?:(?:the |a |these )?{_BUDGET}(?: (?:figures|values))?(?: in the power review)?"
    rf"(?: *: *| (?:of|at|to|for) )|(?:the )?{_LOSS} (?:of|within) |the )?(?:exactly )?)",
    re.ASCII,
)
_CN_PREFIX = re.compile(
    r"^(?:(?:请你|请|帮我|麻烦你|麻烦)?(?:对比|比较|看看|试下|试试|评估|按|先报|退让|设置|用|检查|测一下|看一下|查一下|取|设为)?"
    r"(?:如果|把|允许)?(?:建立和保持|两边|两项)?(?:裕量|余量)?(?:都)?(?:只)?(?:分别)?(?:允许|可以)?(?:最大)?"
    r"(?:损失|降低|减少|下降|退让|退|留)?(?:上限|预算|限额)?(?:设为|设成|为|是|取)?)[：: ]*"
)
_SUFFIX = re.compile(
    rf"(?: (?:cases?|{_BUDGET}|of (?:allowed )?{_LOSS}|{_LOSS}|for the (?:power )?review)"
    r"|,? which runs save power|的?(?:(?:建立和保持|两项)?(?:裕量|余量)(?:损失|退让)(?:上限|预算|限额)?|预算|上限|退让空间|几档|这几档|情况)"
    r"|[，,]?有降功耗的选项吗|分别能节省多少|(?:时|[，,]看看)能省(?:下)?多少功耗|时功耗最低的是哪个|试试|看看|吧|好吗|可以吗)$",
    re.ASCII,
)


def compile_power_budgets(question: str) -> str | None:
    """Only within the fixed host policy. Unknown words or unequal scopes stop."""
    if (
        not isinstance(question, str)
        or not question.isprintable()
        or len(question) > 512
    ):
        return None
    text = re.sub(" +", " ", question.strip().lower()).removesuffix("。")
    text = re.sub(r"[.？?]$", "", text).strip()
    if re.fullmatch(
        r"(?:建立和保持|两项)(?:裕量)?(?:都|均)?(?:不准|不能|不允许)(?:退|退让|变差)(?:[，,]功耗还能降吗)?"
        r"|no slack loss|不允许退让",
        text,
    ):
        return "0"
    if (
        text in ("none", "skip")
        or "/" in text
        or re.search(r"[0-9],[0-9]{3}(?![0-9.])", text)
    ):
        return None
    text = (
        (_CN_PREFIX if re.match(r"[一-鿿]", text) else _PREFIX)
        .sub("", text, count=1)
        .strip()
    )
    text = _SUFFIX.sub("", text.removesuffix("来评估"), count=1).strip()
    if text == "none":
        return None
    numbers = []
    # A trailing unit can apply to the preceding list, never to a following
    # unqualified nonzero value. All explicit units must be picoseconds.
    needs_unit = False
    for raw in _SEPARATOR.split(text):
        match = _NUMBER.fullmatch(raw)
        if not match:
            return None
        name = match["value"]
        value = _WORDS.get(name, name)
        if value[0] in _DIGITS:
            value = "".join("." if c == "点" else str(_DIGITS.index(c)) for c in value)
        if name in ("none", "no slack loss", "不退让") and match["unit"]:
            return None
        if match["unit"]:
            needs_unit = False
        elif value.strip("0."):
            needs_unit = True
        numbers.append(value)
    if needs_unit:
        return None
    budgets = ",".join(numbers)
    loss_budgets(budgets)
    return budgets


def prepare_power_budgets(question: str) -> dict[str, str] | None:
    """Suggest a single literal list in ps. Never evidence of intent or approval."""
    if (
        not isinstance(question, str)
        or len(question) > 512
        or not question.isprintable()
        or re.search(r"[/+−–—%-]|[0-9],[0-9]{3}(?![0-9.])", question)
    ):
        return None
    # No free-form model transcription of measurements. Every digit must
    # belong to one uninterrupted list and the last value must carry a unit.
    digits = list(re.finditer(r"[0-9]+(?:\.[0-9]+)?", question))
    if not digits:
        return None
    start = digits[0].start()
    prefix = question[:start]
    if prefix and (prefix[-1] in ".,，、" or re.search("[A-Za-z_]$", prefix)):
        return None
    end = digits[-1].end()
    final = re.match(rf" *{_UNIT}(?![a-zA-Z0-9_])", question[end:], re.ASCII | re.I)
    if not final:
        return None
    end += final.end()
    suffix = question[end:]
    # Reject common split scopes, secondary units, extra calculations and
    # numbers spelt out around an otherwise valid list. Hosts still review
    # the complete wording before explicitly selecting an operation.
    outside = prefix + " " + suffix
    if re.search(
        r"\b(?:ns|fs|ps|picoseconds?|setup|hold|ignore|only|except|adopt(?:ion)?|sign|area|tns|zero|one|two|three|half|none)\b|"
        r"\b(?:step|stage|run|iteration|candidate|version|under|less|below|strictly|above|over|more|greater|exceed)\b|"
        r"[<>＜＞≤≥]|小于|低于|不足|严格|大于|超过|高于|步骤|阶段|候选|版本|第|不(?:限|用|管)|建立|保持|忽略|仅|只|签核|采用|原因|证明|面积|功率上限|[零一二三四五六七八九十半]|[纳皮飞]秒",
        outside,
        re.I | re.ASCII,
    ):
        return None
    raw = question[start:end]
    candidate = compile_power_budgets(raw)
    if candidate is None or candidate.split(",") != [m[0] for m in digits]:
        return None
    return dict(
        status="needs_investigation",
        question=question,
        quoted=raw,
        proposed_loss_ps=candidate,
    )
