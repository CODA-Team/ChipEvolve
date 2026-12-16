"""Match an entire request and require any explicit negative sample stage to agree."""

from __future__ import annotations

import re

from .inspections import FLOW_STAGES, _LABELS

_STAGES = (
    {s: s for s in FLOW_STAGES}
    | _LABELS
    | {"placement": "place", "放置": "place", "global routing": "global_route"}
)
_STAGE = r"(?:(?:the )?(" + "|".join(_STAGES) + r")(?: stage|阶段)?)"
_PAIR = rf"(?:从|from )?{_STAGE} *(?:->|→|到|至| to ) *{_STAGE}"
_CHECKS = {
    "setup": "setup",
    "建立": "setup",
    "建立时间": "setup",
    "设置": "setup",
    "hold": "hold",
    "保持": "hold",
    "保持时间": "hold",
    "setup和hold": "both",
    "setup and hold": "both",
    "建立和保持": "both",
    "建立时间和保持时间": "both",
    "setup、hold": "both",
    "setup与hold": "both",
    "设置和保持": "both",
    "both": "both",
}
_CHECK = "(" + "|".join(_CHECKS) + ")"
_SLACK = r"(?:时序裕量|裕量|slack|松弛值?)"
_PREFIX = r"(?:请|帮我|请帮我|看看|please )?"
_SHORT = (
    rf"{_PREFIX}{_PAIR}[，,：: ]+(?:{_CHECK} *)?"
    rf"(?:分解(?:新转负路径和裕量降幅|负{_SLACK}(?:样本|路径)?(?:变化)?)|负{_SLACK}(?:变化)?分解|"
    r"break down negative slack(?: changes)?|negative slack breakdown)"
)
_EN = (
    rf"for (?:the )?{_CHECK} (?:samples|paths|checks) with negative slack (?:identified )?(?:at|in|after) {_STAGE},? "
    r"(?:please )?(?:(?:(?:could|can) you )?(?:provide|give|show)(?: me)? (?:a |the )?(?:numerical )?breakdown of |break down )"
    rf"(?:their |the )?slack changes? {_PAIR}"
    r"(?:, (?:preserving|including|specifying|keeping) (?:both )?stage names and check types)?"
)
_CN = (
    rf"(?:对于?|针对|请提供)?在?{_STAGE}中?(?:出现|存在|具有|有)?负{_SLACK}的{_CHECK}(?:违例)?(?:样本|样例|采样|路径)[，,]"
    rf"{_PREFIX}(?:提供|给出|列出|分解|分析)?{_PAIR}(?:各阶段|各自|其)?的?{_SLACK}(?:数值)?变化的?(?:具体)?(?:数值)?(?:明细|分解|分析)?"
    r"(?:[，,]并?保留各?阶段名称(?:和|及)检查类型)?"
)


_PARTS = (
    rf"{_PREFIX}{_PAIR}[，,：:]?(?:的)?{_CHECK}(?:检查)?[，,：:]?"
    rf"(?:目标阶段|目标|后者)?(?:的)?(?:负{_SLACK}|{_SLACK}(?:为负|小于0))的?(?:样本|路径)"
    rf"(?:的|，)?{_SLACK}(?:变化|降幅)(?:的)?(?:分项明细|各分量|怎么分解|如何分解|由哪些(?:部分|分量|项)构成)"
)


# Some questions name the target first. Bind the baseline only at the
# comparison phrase. A question about turning negative has a different cohort.
_NEGATIVE = (
    rf"(?:(?:列出|找出)(?:目标阶段)?{_SLACK}为负的(?:时序)?路径|"
    rf"哪些(?:时序)?路径的?{_SLACK}为负)"
)
_COMPONENTS = (
    rf"(?:{_SLACK})?变化(?:的)?(?:构成)?(?:分量|由哪些(?:分量|部分|项)(?:组成|构成))"
)
_REQUEST = rf"(?:检查)?{_CHECK}(?:时序|违例)?[，,]?{_NEGATIVE}[，,？?](?:并?(?:说明|列出)|以及)?其?"
_RELATIVE = rf"在{_STAGE}[，,]?{_REQUEST}相对(?:于)?{_STAGE}[的，,]?{_COMPONENTS}"
_EXPLICIT = rf"{_PAIR}[，,]{_REQUEST}(?:相对于基准的)?(?:各分量变化|{_COMPONENTS})"


def compile_timing(question: str) -> dict[str, str] | None:
    """Select a numerical breakdown only. No wording grants execution authority."""
    if (
        not isinstance(question, str)
        or len(question) > 4096
        or not question.isprintable()
    ):
        return None
    text = re.sub(" +", " ", question.strip().lower())
    text = re.sub(r"[?？。.]$", "", text)
    if any("\u4e00" <= c <= "\u9fff" for c in text):
        text = re.sub(r"(?<=[一-鿿，：]) | (?=[一-鿿，：])", "", text)
    if m := re.fullmatch(r"([a-z_]+) ([a-z_]+) (setup|hold|both)", text):
        a, b, check = m.groups()
        if a not in FLOW_STAGES or b not in FLOW_STAGES:
            return None
    elif m := re.fullmatch(_SHORT, text) or re.fullmatch(_PARTS, text):
        a, b, check = m.groups()
    elif m := re.fullmatch(_RELATIVE, text):
        b, check, a = m.groups()
    elif m := re.fullmatch(_EXPLICIT, text):
        a, b, check = m.groups()
    elif m := re.fullmatch(_EN, text):
        check, target, a, b = m.groups()
        if _STAGES[b] != _STAGES[target]:
            return None
    elif m := re.fullmatch(_CN, text):
        target, check, a, b = m.groups()
        if _STAGES[b] != _STAGES[target]:
            return None
    else:
        return None
    if _STAGES[a] == _STAGES[b]:
        return None
    return dict(
        before=_STAGES[a], after=_STAGES[b], check=_CHECKS[check] if check else "both"
    )
