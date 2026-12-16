"""Parse complete field requests on a single fixed path, without I/O."""

from __future__ import annotations

import re

_FIELDS = {
    "slack_ns": ("slack", "timing slack", "slack in ns", "裕量", "时序裕量"),
    "arrival_ns": ("arrival", "arrival time", "到达时间"),
    "required_ns": ("required", "required time", "要求时间", "需求时间"),
    "data_pin_names": (
        "data pins",
        "data path pins",
        "data pin sequence",
        "ordered data pin names",
        "ordered data path pins",
        "data pin names",
        "数据路径引脚",
        "数据路径引脚序列",
    ),
    "max_slew_ns,max_slew_pin": (
        "peak slew",
        "max slew",
        "maximum slew",
        "worst slew",
        "最大转换时间",
        "最大slew",
    ),
    "max_capacitance_ff,max_capacitance_pin": (
        "peak capacitance",
        "maximum capacitance",
        "max capacitance",
        "最大电容",
        "最大负载电容",
    ),
    "bbox_um": (
        "instance bbox",
        "instance bbox union",
        "union bounding box of the cells",
        "cell bbox union",
        "实例包围盒",
        "实例包围盒并集",
    ),
    "instance_count": (
        "instance count",
        "distinct instance count",
        "实例数",
        "实例数量",
    ),
    "macro_count": ("macro count", "宏单元数", "宏数量"),
    "net_count": ("net count", "distinct net count", "网络数", "网数"),
    "cell_increment_ns": (
        "cell delay",
        "cell increments",
        "单元延迟",
        "单元延迟增量",
        "单元延迟增量总和",
        "单元延迟总和",
    ),
    "wire_increment_ns": (
        "wire delay",
        "wire increments",
        "连线延迟",
        "线延迟",
        "连线延迟增量",
        "线延迟增量",
        "连线延迟总和",
        "连线延迟增量总和",
    ),
    "largest_increment_ns,from_pin,to_pin": (
        "largest increment",
        "largest adjacent increment",
        "最大相邻增量",
        "最大相邻延迟增量",
        "相邻点最大延迟增量",
    ),
    "group": ("path group", "timing group", "路径组"),
    "corner": ("corner", "timing corner", "工艺角"),
    "source": ("source", "数据来源"),
    "ideal_clocks": ("ideal clocks", "whether the clocks are ideal", "理想时钟"),
    "slack_change_ns": (
        "last minus first slack",
        "slack change from first to last",
        "slack change (last minus first)",
        "change in slack, last observation minus first",
        "末阶段减首阶段的裕量差",
        "最后阶段减第一阶段的裕量差",
        "末阶段裕量减首阶段裕量",
        "从头到尾的裕量变化量",
    ),
}
_NAMES = {term: key for key, terms in _FIELDS.items() for term in terms}


_REQUEST = r"^(?:(?:can|could) you |please |麻烦|请)?(?:show (?:me )?|list |give (?:me )?|tell me |what (?:is|are) |列出|显示|查询|给出|给我|只要)?(?:the )?"
_EACH = r"(?:per stage|(?:at|for|in) each stage|by stage)"
_CN = r"(?:各阶段|逐阶段|每个阶段|两(?:个)?阶段|三(?:个)?阶段)"
_PEAK = re.compile(
    r"(peak|maximum|max|worst) (slew|capacitance)(?: and (?:the )?(?:associated pin|pin it occurs on)|和对应引脚)"
)
_COUNT = re.compile(
    r"how many (?:distinct )?(instances|nets|macros) (?:are on the data path|does this path touch)"
)
_SEP = re.compile(r"\s*(?:、|，|, and |,|(?<!总)和|及|与| and )\s*")


def _field(text):
    if text in _NAMES:
        return _NAMES[text]
    if m := _COUNT.fullmatch(text):
        return {
            "instances": "instance_count",
            "nets": "net_count",
            "macros": "macro_count",
        }[m[1]]
    if m := _PEAK.fullmatch(text):
        return _NAMES.get(m[1] + " " + m[2])
    m = re.fullmatch(r"(.+?)(?:和对应引脚|，以及对应的前后引脚)", text)
    if m:
        names = _NAMES.get(m[1], "")
        if names.endswith("from_pin,to_pin") or (
            names.endswith("_pin") and "前后" not in text
        ):
            return names
    return None


def compile_path_question(
    text: str, *, count: int = 1, at: str | None = None
) -> str | None:
    """Return comma-separated fields for one bound path, or decline the entire request."""
    if type(count) is not int or not 1 <= count <= 3:
        raise ValueError("expected one to three stages")
    if not isinstance(text, str) or len(text) > 1024 or not text.isprintable():
        return None
    text = re.sub(r" +", " ", text.strip().lower()).rstrip("。?？.")
    each = re.search(_CN + "|" + _EACH, text)
    if each and (at is not None or count == 1):
        return None
    if (count != 2 and re.search("两(?:个)?阶段", text)) or (
        count != 3 and re.search("三(?:个)?阶段", text)
    ):
        return None
    text = re.sub(r"^分别", "", text)
    text = re.sub(_REQUEST, "", text)
    text = re.sub(r"^(?:" + _CN + r"的?|for each stage,? )", "", text)
    text = re.sub(_REQUEST, "", text)
    text = re.sub(" " + _EACH + "$", "", text)
    if text.endswith(", in microns"):
        text = re.sub(" " + _EACH + "$", "", text.removesuffix(", in microns"))
        return "bbox_um" if _field(text) == "bbox_um" else None
    if re.fullmatch(
        r"how did slack change from the first stage to the last(?:\? just the difference)?",
        text,
    ):
        return "slack_change_ns" if count > 1 and at is None else None
    text = text.removesuffix("一起报一下")
    whole = _field(text)
    if whole:
        fields = whole.split(",")
    else:
        fields = []
        for term in _SEP.split(text):
            name = _field(term)
            if not name:
                return None
            fields.extend(name.split(","))
    if "slack_change_ns" in fields and (count < 2 or at is not None):
        return None
    if not fields or len(set(fields)) != len(fields):
        return None
    return ",".join(fields)
