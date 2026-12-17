"""Match deployment-approved literal timing requests with typed numeric slots."""

from __future__ import annotations

import re

from .timing_focus import _COUNT, _COVERAGE, _PS, _SHORT, compile_timing_focus

_SLOT = re.compile(r"\{(n|ps)\}")
_VALUES = {"n": _COUNT, "ps": _PS}


def _pattern(text):
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text) > 512
        or not text.isprintable()
    ):
        raise ValueError("invalid timing template text")
    parts = []
    slots = set()
    pos = 0
    for m in _SLOT.finditer(text):
        name = m[1]
        a, b = m.span()
        # Do not capture only a portion of a quantity or accept adjacent slots.
        if (
            name in slots
            or (a and text[a - 1] in "0123456789.}")
            or (b < len(text) and text[b] in "0123456789{")
            or re.match(r"[.][0-9]", text[b:])
        ):
            raise ValueError("ambiguous timing template quantity")
        parts.extend([re.escape(text[pos:a]), f"(?P<{name}>{_VALUES[name]})"])
        slots.add(name)
        pos = b
    literal = _SLOT.sub("", text)
    if not literal.strip() or "{" in literal or "}" in literal:
        raise ValueError("expected literal timing template with optional {n} and {ps}")
    parts.append(re.escape(text[pos:]))
    return re.compile("".join(parts)), slots


def _fill(code, values):
    return _SLOT.sub(lambda m: values[m[1]], code)


def approved_rules(templates):
    """Only the host supplies templates. Neither regex nor executable text is accepted."""
    if not isinstance(templates, dict):
        raise ValueError("expected a timing template mapping")
    for text, codes in templates.items():
        pattern, slots = _pattern(text)
        if not isinstance(codes, list) or not codes:
            raise ValueError("expected a nonempty timing template selection list")
        for code in codes:
            if not isinstance(code, str):
                raise ValueError("expected a timing selection string")
            fields = code.split(" ")
            probe = _fill(code, {"n": "2", "ps": "0.5"})
            if (
                len(fields) not in (4, 5)
                or not (_SHORT.fullmatch(probe) or _COVERAGE.fullmatch(probe))
                or set(_SLOT.findall(code)) != slots
                or ("n" in slots and fields[3] not in ("{n}", ">={n}"))
                or ("ps" in slots and (len(fields) != 5 or fields[4] != "{ps}"))
                or not compile_timing_focus(probe)
            ):
                raise ValueError(
                    "bind every timing slot to the corresponding count or minimum"
                )
        yield pattern, codes


def apply_rules(rules, question, builtin):
    result = builtin
    template = None
    for pattern, codes in rules:
        if match := pattern.fullmatch(question):
            filled = [_fill(code, match.groupdict()) for code in codes]
            if template is not None or (result is not None and filled != result):
                return None, "ambiguous"
            template = pattern
            result = filled
    return result, "template" if template else None
