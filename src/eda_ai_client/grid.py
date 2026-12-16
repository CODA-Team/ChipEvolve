"""Parse exact layer selections and check the semantics of verified routing facts."""

from __future__ import annotations

import math
import re
from pathlib import PurePosixPath

_NAME = r"[A-Za-z][A-Za-z0-9_.-]{0,63}"


def layers(value):
    if not isinstance(value, str):
        raise ValueError("expected layer list")
    names = value.split(",")
    if len(set(names)) != len(names) or any(not re.fullmatch(_NAME, n) for n in names):
        raise ValueError("expected distinct exact layer names")
    return names


def _scope(names):
    if "-" not in names:
        return names
    pair = re.fullmatch(r"([a-zA-Z_]+)(0|[1-9][0-9]{0,3})-\1(0|[1-9][0-9]{0,3})", names)
    if not pair or not 0 <= int(pair[3]) - int(pair[2]) < 128:
        return None
    return ",".join(pair[1] + str(i) for i in range(int(pair[2]), int(pair[3]) + 1))


_LIST = rf"({_NAME}(?:,{_NAME})*)"
_TOP = r"(10|[1-9])"
_RANK = r"grid overflow|网格溢出排名"
_JOIN = r"routing hotspots?|拥塞热点"


def request(text):
    """A dash denotes an inclusive numeric range in questions only."""

    def plan(names, operation, number):
        if expanded := _scope(names):
            kind = (
                "grid_rank"
                if re.fullmatch(_RANK, operation, re.I | re.ASCII)
                else "hotspots"
            )
            return dict(task=kind, layers=expanded, limit=number or "1")
        return None

    flags = re.ASCII | re.I
    suffix = re.fullmatch(
        rf"{_LIST}(?:\s+|\s*的\s*|(?=[拥网]))({_JOIN}|{_RANK})(?:\s*(?:top\s*|前\s*){_TOP}(?:个)?)?",
        text,
        flags,
    )
    if suffix:
        return plan(*suffix.groups())
    prefix = re.fullmatch(
        rf"(?:the )?top +{_TOP} +({_JOIN}|{_RANK}) (?:on|in|across|for) {_LIST}",
        text,
        flags,
    )
    if prefix:
        return plan(prefix[3], prefix[2], prefix[1])
    chinese = re.fullmatch(
        rf"{_LIST}\s*的?前\s*{_TOP}\s*个(拥塞热点|网格溢出排名)", text, flags
    )
    if chinese:
        return plan(chinese[1], chinese[3], chinese[2])
    return _natural(text)


_METAL = r"[a-zA-Z_]+[0-9]{1,4}"
_CONNECT = r"(?:[,，、] *(?:and +)?|和|与|and +)"
_GROUP = rf"({_METAL} *(?:-|–|到|至|\bthrough\b) *{_METAL}|{_METAL}(?: *(?:层 *)?{_CONNECT} *{_METAL})*)"
_CN_NUMBERS = "一二三四五六七八九十"
_N = rf"(10|[1-9{_CN_NUMBERS}])"


def _natural(text):
    """Parse one pooled rank. Never infer contiguous layers from a list."""
    if len(text) > 768 or not re.search(r"overflow|溢出", text, re.I):
        return None
    flags = re.ASCII | re.I
    # An overlap suffix changes the operation. Require explicit names/counts.
    extra = re.search(
        r"(?:,? (?:including|with|and (?:include|give)) (?:the )?counts of overlapping standard cells and macros,? "
        r"(?:along with|and(?: list)?) (?:the )?macro names|"
        r"[，,](?:包括|并列出|给出)(?:重叠|相交)的?标准单元数(?:量)?[、和与]宏(?:单元)?数(?:量)?"
        r"(?:以及|及|和|与)(?:对应的)?宏(?:单元)?名(?:称)?)$",
        text,
        flags,
    )
    if extra:
        text = text[: extra.start()]
    text = re.sub(
        r"^(?:(?:can|could) you (?:provide|show|list)|which are|what are|(?:please )?(?:show|give me|list|find)) +|"
        r"^(?:请)?(?:帮我)?(?:提供|找出|列出|给出|查询) *",
        "",
        text,
        flags=flags,
    )
    top = rf"(?:the )?top +{_TOP} +grid cells?"
    by = r"(?:ranked |sorted )?by overflow"
    where = rf"(?:in|on|across|for) (?:layers? )?{_GROUP}"
    zh = rf"{_GROUP} *层?(?:中|上|内)?[，, ]*"
    rank = rf"(?:按)?溢出(?:量|情况)?(?:排名|排序)前 *{_N} *个?的?网格单元"
    for pattern, reverse in (
        (rf"{top} {where} {by}", True),
        (rf"{top} {by} {where}", True),
        (rf"{where},? {top} {by}", False),
        (rf"{zh}{rank}", False),
        (rf"按溢出量从高到低列出{zh}排名前 *{_N} *个?的?网格单元", False),
    ):
        match = re.fullmatch(pattern, text, flags)
        if not match:
            continue
        raw, number = match.groups()[::-1] if reverse else match.groups()
        return _plan(raw, number, extra)
    return None


def _plan(raw, number, overlap):
    if number in _CN_NUMBERS:
        number = str(1 + _CN_NUMBERS.index(number))
    values = re.findall(_METAL, raw)
    between = raw[len(values[0]) : -len(values[-1])].strip()
    if len(values) == 2 and between.lower() in ("-", "–", "到", "至", "through"):
        names = _scope("-".join(values))
    else:
        names = ",".join(values)
    if names:
        return dict(
            task="hotspots" if overlap else "grid_rank", layers=names, limit=number
        )
    return None


def propose(text):
    """Extract one read for a human or agent to investigate. Never an answer."""
    flags = re.ASCII | re.I
    if (
        len(text) > 768
        or not re.search(r"overflow|溢出", text, flags)
        or not re.search(r"grid cells?|网格|格单元", text, flags)
        or re.search(
            r"\b(?:each|per|every|excluding|only|versus|instead|why|cause)\b|每|各层|分别|只|原因|为何|排除|仅|而非|详细布线|布局",
            text,
            flags,
        )
    ):
        return None
    # Restrict suggestions to one explicit numbered layer group and one N.
    # Preserve the exact names. Reject another group or unexplained numbers.
    spans = list(
        re.finditer(rf"(?<![\w./-]){_GROUP}(?![\w./-])", text.rstrip(".?？。"), flags)
    )
    if len(spans) != 1:
        return None
    group = spans[0]
    rest = text[: group.start()] + " " + text[group.end() :]
    limits = list(re.finditer(rf"(?:\btop\s*|前\s*|顶层\s*){_N}(?![0-9])", rest, flags))
    if len(limits) != 1 or re.search(
        r"[0-9]", rest[: limits[0].start()] + rest[limits[0].end() :]
    ):
        return None
    overlap = re.search(r"overlap|intersect|重叠|相交", rest, flags)
    if not overlap and re.search(r"macro|standard.cell|宏|标准单元", rest, flags):
        return None
    return _plan(group[1], limits[0][1], overlap)


def report(text, stages, fields):
    """A typed single-cell report must specify the supported tie policy in full."""
    if fields != {"layer", "x_index", "y_index", "capacity", "usage", "overflow"}:
        return None
    match = re.fullmatch(
        rf"among {_LIST}, find the global-routing grid cell with (?:greatest|maximum) overflow "
        r"\(usage-capacity clamped at zero\), ties by utilization \(usage/capacity\) descending, "
        r"then layer number and x/y grid index ascending\. zero capacity uses utilization zero for this tie rule\. "
        r"give layer, indices, capacity, usage and overflow\. use the original congestion grid report",
        text,
        re.ASCII | re.I,
    )
    if not match or "global_route" not in stages or not (names := _scope(match[1])):
        return None
    # 'Layer number' is unambiguous only for one family of numbered layers.
    numbered = [re.fullmatch(r"([a-zA-Z_]+)(0|[1-9][0-9]*)", n) for n in layers(names)]
    if not all(numbered) or len({m[1] for m in numbered}) != 1:
        return None
    return dict(
        snapshot=stages["global_route"], task="grid_rank", layers=names, limit="1"
    )


def _uint(value):
    return type(value) is int and value >= 0


def _source(entry, scope, kind):
    (source,) = entry["sources"]
    return (
        entry["snapshot"] == scope
        and source["category"] == kind
        and isinstance(source["artifact_id"], str)
        and source["artifact_id"]
        and re.fullmatch("[0-9a-f]{64}", source["sha256"])
    )


def _geometry(row, entry, scope, scale):
    info = row["overlap"]
    macros = info["macro_names"]
    return (
        _source(entry, scope, "raw_design_database")
        and entry["dbu_per_micron"] == scale
        and entry["bbox_dbu"] == row["bbox_dbu"]
        and _uint(entry["declared"])
        and _uint(entry["indexed"])
        and entry["indexed"] == entry["declared"]
        and all(
            entry["coverage"][k] == "parsed"
            for k in ("instances", "location", "macro_classification")
        )
        and _uint(info["standard_cell_count"])
        and _uint(info["macro_count"])
        and info["macro_count"] == len(macros)
        and macros == sorted(set(macros))
        and all(isinstance(s, str) and s.strip() for s in macros)
        and info["macro_count"] + info["standard_cell_count"] <= entry["declared"]
    )


def verified(data, query):
    """Check scope, provenance, projected regions, rank order and unit conversions."""
    if query["task"] not in ("grid_rank", "hotspots"):
        return True
    a = data["answer"]
    if data["missing_fields"]:
        return not a
    proof = data["proof"]
    grid = proof["grid"]
    scope = data["scope"]
    source = grid["grid"]
    scale = grid["dbu_per_micron"]
    counts = grid["counts"]
    cells = a["cells"]
    joined = query["task"] == "hotspots"
    path = PurePosixPath(source["relative_path"])
    if not (
        _source(grid, scope, "raw_flow_metadata")
        and grid["sources"][0]["logical_path"] == "inputs/native_manifest.json"
        and all(
            isinstance(scope[k], str) and scope[k].strip()
            for k in ("snapshot_id", "design_id", "revision_id", "run_id", "stage")
        )
        and source["relative_path"] == path.as_posix()
        and len(path.parts) == 5
        and path.parts[0] == "reports"
        and ".." not in path.parts
        and path.parts[2:]
        == (
            scope["design_id"],
            scope["revision_id"],
            scope["stage"] + ".congestion.tsv",
        )
        and re.fullmatch("[0-9a-f]{64}", source["sha256"])
        and _uint(source["size_bytes"])
        and source["size_bytes"]
        and _uint(scale)
        and scale > 0
        and set(counts) == set(layers(query["layers"]))
        and all(_uint(n) and n > 0 for n in counts.values())
        and len(set(counts.values())) == 1
        and _uint(a["cell_count"])
        and sum(counts.values()) == a["cell_count"]
        and _uint(a["overflow_cell_count"])
        and a["overflow_cell_count"] <= a["cell_count"]
        and len(cells) == min(a["cell_count"], int(query.get("limit", 1)))
        and set(proof)
        == {"grid", *("region." + str(i) for i in range(len(cells)) if joined)}
        and grid["selected_lines"] == [c["source_line"] for c in cells]
        and len(set(grid["selected_lines"])) == len(cells)
    ):
        return False
    previous = None
    seen = set()
    for i, row in enumerate(cells):
        cap, use, over, ratio = (
            row[k] for k in ("capacity", "usage", "overflow", "utilization")
        )
        xi, yi = row["x_index"], row["y_index"]
        name = row["layer"]
        box = row["bbox_dbu"]
        if not (
            name in counts
            and _uint(xi)
            and _uint(yi)
            and (name, xi, yi) not in seen
            and _uint(row["source_line"])
            and row["source_line"] > 0
            and all(
                type(n) in (int, float) and math.isfinite(n) and n >= 0
                for n in (cap, use, over, ratio)
            )
            and (over > 0) == (use > cap)
            and math.isclose(over, max(0, use - cap), abs_tol=1e-9)
            and ratio == (use / cap if cap else 0)
            and len(box) == 4
            and all(type(n) is int for n in box)
            and box[0] < box[2]
            and box[1] < box[3]
            and row["bbox_um"] == [v / scale for v in box]
            and ("overlap" in row) == joined
            and (not joined or _geometry(row, proof["region." + str(i)], scope, scale))
        ):
            return False
        seen.add((name, xi, yi))
        suffix = re.fullmatch(r"(.*?)(\d+)", name)
        layer_key = (suffix[1], int(suffix[2])) if suffix else (name, -1)
        order = (-over, -ratio, layer_key, xi, yi, name)
        if previous is not None and order <= previous:
            return False
        previous = order
    total = a["total_overflow"]
    return (
        type(total) in (float, int)
        and math.isfinite(total)
        and (
            total >= (subtotal := sum(c["overflow"] for c in cells))
            or math.isclose(total, subtotal)
        )
        and (a["overflow_cell_count"] > len(cells) or math.isclose(total, subtotal))
        and (total > 0) == (a["overflow_cell_count"] > 0) == (cells[0]["overflow"] > 0)
        and sum(c["overflow"] > 0 for c in cells)
        == min(len(cells), a["overflow_cell_count"])
    )


def grid_text(result, packet):
    """Render the verified read directly, keeping the distinction between rank and violation."""
    data = packet["data"]
    scope = data["scope"]
    header = f"{scope['run_id']} · {scope['stage']} · {data['selectors']['layers']}"
    if result["status"] != "available":
        return (
            header
            + "。证据不全，无法确认完整排名。缺少 "
            + "、".join(result["missing"])
            + "。"
        )
    answer = result["answer"]
    lines = [
        header
        + f"。共 {answer['cell_count']} 个网格，{answer['overflow_cell_count']} 个有溢出，溢出量合计 {answer['total_overflow']}。"
    ]
    for i, row in enumerate(answer["cells"], 1):
        x, y = row["x_index"], row["y_index"]
        item = (
            f"{i}. {row['layer']} ({x}, {y}) 使用量 {row['usage']}，容量 {row['capacity']}，"
            f"溢出 {row['overflow']}，范围 {row['bbox_um']} µm，原表第 {row['source_line']} 行。"
        )
        if "overlap" in row:
            hits = row["overlap"]
            item += f"重叠标准单元 {hits['standard_cell_count']} 个，宏 {hits['macro_count']} 个。"
            if hits["macro_names"]:
                item += "宏名 " + "、".join(hits["macro_names"]) + "。"
        lines.append(item)
    if result["task"] == "hotspots":
        lines.append("仅统计正面积重叠，无法据此判定拥塞原因。")
    return "\n".join(lines)
