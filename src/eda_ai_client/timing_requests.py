"""Compile a complete timing question list before any read or submission."""

from __future__ import annotations

import re
from typing import Any

from .timing_focus import _COUNT, _PS, compile_timing_focus
from .timing_templates import apply_rules, approved_rules

# The first number always belongs to setup in the two-budget form.
_SHORT = re.compile(
    rf"both (all|new|old) (cover(?:-wire|-cell)?) ({_COUNT})(?:/({_COUNT}))?(?: ({_PS}))?"
)


def _cover(text):
    if m := _SHORT.fullmatch(text):
        group, metric, first, second, minimum = m.groups()
        tail = f" {minimum}" if minimum else ""
        return [
            f"setup {group} {metric} {first}{tail}",
            f"hold {group} {metric} {second or first}{tail}",
        ]
    from .timing_phrases import cover_phrases

    return cover_phrases(text)


def _canonical(plan):
    count = f">={plan['min_paths']}" if "min_paths" in plan else str(plan["limit"])
    tail = f" {plan['min_ps']}" if plan["min_ps"] is not None else ""
    return f"{plan['check']} {plan['population']} {plan['metric']} {count}{tail}"


_BREAK = re.compile(
    r" *(?:[;；]|[.?!] +(?=(?:also|separately|independently|in addition|list|give|show)\b)"
    r"|[。？](?= *(?:另|列出|给出))) *"
)
_ADD = re.compile(
    r"^(?:(?:also(?: independently)?|separately|independently|in addition),? |另(?:外|请)?[，,]? *)"
)


def _single(text):
    if plan := compile_timing_focus(text):
        return [_canonical(plan)]
    if m := re.fullmatch(r"(?:请)?(?:列出|给出) *((?:setup|hold|建立|保持).+)", text):
        if plan := compile_timing_focus(m[1]):
            if "min_paths" not in plan:
                return [_canonical(plan)]
    return _cover(text)


def _builtin(question):
    text = re.sub(" +", " ", question.lower().strip())
    if codes := _single(text):
        return codes
    # Independent requests must each specify their own complete scope.
    # Never infer shared filters, splice approved templates or return a
    # partially understood list. Keep duplicate references in the message.
    parts = _BREAK.split(text)
    if len(parts) < 2:
        return None
    codes = []
    for i, part in enumerate(parts):
        request = _ADD.sub("", part) if i else part
        if not request or not (result := _single(request)):
            return None
        codes.extend(result)
    return codes


def compile_timing_requests(
    questions: list[str], *, check: str, templates: dict[str, list[str]] | None = None
) -> dict[str, Any]:
    """Bind whole messages to unique, one-based focus selections. No I/O.

    A message that cannot be represented in full has no bindings. Callers
    must keep it open, even when all other questions can be answered.
    """
    if (
        check not in ("both", "setup", "hold")
        or not isinstance(questions, list)
        or not questions
    ):
        raise ValueError("expected the review check and a nonempty question list")
    rules = list(approved_rules({} if templates is None else templates))
    items = []
    unique = {}
    segments = False
    for question in questions:
        if (
            not isinstance(question, str)
            or not question.strip()
            or not question.isprintable()
        ):
            raise ValueError("expected nonempty printable timing questions")
        item = dict(question=question)
        items.append(item)
        if len(question) > 512:
            item["reason"] = "unrecognized"
            continue
        codes = _builtin(question)
        codes, source = apply_rules(rules, question, codes)
        if not codes:
            item["reason"] = source or "unrecognized"
            continue
        plans = [compile_timing_focus(code) for code in codes]
        if not all(plans):
            item["reason"] = "unrecognized"
            continue
        if any(check not in ("both", p["check"]) for p in plans):
            item["reason"] = "outside_review"
            continue
        if source:
            item["source"] = source
        segments |= any(p["metric"].startswith(("shared", "cover")) for p in plans)
        item["selections"] = [
            unique.setdefault(code, len(unique) + 1) for code in codes
        ]
    return dict(items=items, selections=list(unique), segments=segments)
