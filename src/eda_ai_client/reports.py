"""Bind slots in an explicitly requested engineering report.

Only for hosts where a typed field contract determines the deliverable. No
inference from example values, dataset identities, previously observed answers,
or the positions of fields. Free-form investigations use the ordinary planner.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from .facts import selectors
from .preparation import _IDENT, _QUOTED_IDENT

_FLAGS = re.I | re.ASCII
_DIGITS = {
    n: str(i)
    for i, n in enumerate("one two three four five six seven eight nine ten".split(), 1)
}
_N = r"(?:[0-9]+|" + "|".join(_DIGITS) + r")"
_STAGE = r"[a-z][a-z0-9_]*"
# Extract only role-bound identifiers. Do not fold case, trim subscripts or
# replace hierarchy separators in names.
_SLOT = {
    "members": r"\binstances?\s+(\[\s*\".*?\"])",
    "net": rf"\bnet\s+({_IDENT})(?=[,;]|\s+at\b|$)",
    "reference": rf"\b(?:nearest|closest)\s+(?:instances?|cells?)\s+to\s+({_IDENT})(?=[,;\s]|$)",
    "pair": rf"\bbetween\s+({_IDENT})\s+and\s+({_IDENT})(?=[,;\s]|$)",
    "moving": rf"\b(?:compare|displacement of|movement of)\s+(?:instance\s+)?({_IDENT})\s+(?:between|from|across)\b",
    "path": rf"\bfrom\s+({_IDENT})\s+to\s+({_IDENT})(?=[,;\s]|$)",
    "target": rf"\bto\s+(?:the\s+)?(?:explicit\s+)?endpoint\s+({_IDENT})(?=[,;\s]|$)",
}


def _one(pattern: str, text: str) -> tuple[str, ...]:
    matches = list(re.finditer(pattern, text, _FLAGS))
    if len(matches) != 1:
        raise ValueError("expected one value per slot")
    return matches[0].groups()


def _limit(text: str, pattern: str) -> str:
    n = _one(pattern, text)[0].lower()
    return _DIGITS.get(n, n)


def _single(
    text: str, stage: str, fields: set[str], members: set[str]
) -> dict[str, Any]:
    opts: dict[str, Any] = {}

    def has(pattern: str) -> bool:
        return bool(re.search(pattern, text, _FLAGS))

    if "instances" in fields and any(
        k.startswith("signal_") and k.endswith("_pins") for k in members
    ):
        if not has(r"native pin") or not has("signal"):
            raise ValueError
        names = json.loads(_one(_SLOT["members"], text)[0])
        opts = dict(task="pin_counts", members=names)
    elif "receiving_instance_count" in fields and has(r"receiving[ -]instances?"):
        opts = dict(task="receivers", name=_one(_SLOT["net"], text)[0])
        if has(r"\b(?:descending|macro|macros|standard cells?)\b"):
            raise ValueError
        if has(r"\b(?:first|last)\b"):
            opts["limit"] = _limit(text, rf"\bfirst and last\s+({_N})\b")
    elif "shared_net_count" in fields and has(r"shared signal nets?"):
        a, b = _one(_SLOT["pair"], text)
        if has("descending"):
            raise ValueError
        opts = dict(task="pair", name=a, with_instance=b, limit="10")
    elif "nets" in fields and has("signal nets") and has(r"load.pin count|fanout"):
        opts = dict(task="fanout")
    elif (
        "instances" in fields
        and "bbox_area_um2" in members
        and has(r"(?:bounding.box|bbox) area")
    ):
        opts = dict(task="largest")
    elif "instances" in fields and "distance_um" in members and has("manhattan"):
        if has("including the reference"):
            raise ValueError
        opts = dict(
            task="nearest",
            name=_one(_SLOT["reference"], text)[0],
            limit=_limit(text, rf"\b({_N})\s+(?:nearest|closest)\b"),
        )
    elif fields.intersection({"load_ff", "endpoints", "slack_ns"}):
        check = _one(r"\b(setup|hold)\b", text)[0].lower()
        if has(
            r"\b(?:specific|only|except|group\s+\w+|corner)\b|ascending slack|descending"
        ):
            raise ValueError
        if (
            "load_ff" in fields
            and has(r"(?:maximum|peak) (?:reported )?(?:capacitance|load)")
            and not has("last")
        ):
            start, end = _one(_SLOT["path"], text)
            opts = dict(task="peak_load", startpoint=start, endpoint=end, check=check)
        elif (
            "endpoints" in fields
            and has(r"worst (?:stored|sampled)")
            and not has(r"\bfrom\b|to pin|to endpoint")
        ):
            opts = dict(task="path_map", check=check)
        elif has("original") and has("worst") and not has(r"\bfrom\b"):
            opts = dict(
                task="directed", check=check, endpoint=_one(_SLOT["target"], text)[0]
            )
    if not opts:
        raise ValueError
    task = opts["task"]
    if task in ("fanout", "largest"):
        opts["limit"] = _limit(text, rf"\btop\s+({_N})\b")
        if not has(r"(?:count|fanout|area)(?:\s+is)?\s+descending"):
            raise ValueError
    if task in ("fanout", "largest", "nearest"):
        if has(
            r"\b(?:macros?|standard.cells?|filtered|within|region|excluding (?!the reference)|under|over)\b"
        ):
            raise ValueError
        if has(r"\bties?\b") and not has(
            r"name\s+" + ("descending" if task == "largest" else "ascending")
        ):
            raise ValueError
    return dict(snapshot=stage, **selectors(opts.pop("task"), opts))


# A comma or "and" delimits an unquoted connectivity role unambiguously.
# Keep native ODB escapes byte-for-byte, including on the second owner.
_LINK_NAME = r"[A-Za-z0-9_$](?:[A-Za-z0-9_.$/\[\]:-]|\\[\[\]$\\])*"
_LINK_IDENT = rf'(?:{_LINK_NAME}|"[^"\n]+")'


def _link_match(text):
    cell = re.match(
        rf"^for (instance|macro|(?:shared )?net) ({_LINK_IDENT})(?=,| at )",
        text,
        _FLAGS,
    )
    pair = re.match(rf"^for ({_LINK_IDENT}) and ({_LINK_IDENT}),", text, _FLAGS)
    return cell, pair


def _connection(text, stages, fields, current):
    """Bind explicit slots for host-certified connectivity contracts only."""
    cell, pair = _link_match(text)
    if not (cell or pair):
        return None
    if pair:
        task = "shared_links"
        opts = dict(name=pair[1].strip('"'), with_instance=pair[2].strip('"'))
        if not fields.intersection(
            {"first_three_shared_nets", "first_shared_nets", "shared_net_count"}
        ):
            return None
    else:
        task = cell[1].lower().split()[-1] + "_links"
        opts = dict(name=cell[2].strip('"'))
        if not fields.intersection(
            {
                "orientation",
                "signal_pin_count",
                "pins",
                "nets",
                "load_count",
                "drivers",
                "macro_count",
                "load_change",
            }
        ):
            return None
    body = text[(pair or cell).end() :]

    def has(pattern):
        return bool(re.search(pattern, body, _FLAGS))

    if (
        has(
            r"\b(?:or|where|except|not including|either|region|most|fewest|largest|sort by|run|update|second|bottom|constraint|fix|omit|total length|less than|more than|greater than|at least|at most)\b|[<>]"
        )
        or has(rf"\b(?:for|and) (?:instance|macro|net) ({_LINK_IDENT})(?=,| at )")
        or has(
            r"\b(?:across|between (?!macros\b|instances\b)|from|during|before|after|previous|current|latest|stage|snapshot)\b"
        )
        or has(r"\b(?:name|names|pin|pins) descending|load count ascending")
        or (task != "net_links" and has(r"\blast\b"))
        or has(
            r"\b(?:alter|patch|edit|modify|recompute|recalculate|repeat|additional|apply|change settings|save|generate|rebuild)\b"
        )
    ):
        raise ValueError
    if "pins" in fields and not has(r"\binput signal\b"):
        raise ValueError
    if "nets" in fields and not (
        has(r"\boutput signal\b")
        and has("load count descending")
        and has("name ascending")
    ):
        raise ValueError
    if task == "shared_links" and not (
        has("shared")
        and has("signal")
        and ("distance_um" not in fields or has("manhattan"))
    ):
        raise ValueError
    if task == "net_links" and not has(r"\b(?:load|receiving|drivers?)\b"):
        raise ValueError
    limit = re.findall(rf"\b(?:top|first(?:/last)?|last) ({_N})\b", body, _FLAGS)
    if len(limit) > 1:
        raise ValueError
    if limit:
        word = limit[0].lower()
        opts["limit"] = _DIGITS.get(word, word)
    elif fields.intersection(
        {"pins", "nets", "first_macros", "last_macros", "first_shared_nets"}
    ):
        raise ValueError
    if (
        any(k.startswith(("first_three_", "last_three_")) for k in fields)
        and opts.get("limit") != "3"
    ):
        raise ValueError
    if "load_change" in fields:
        start, end = _one(rf"\bin ({_STAGE}) and ({_STAGE})(?=[,;. ]|$)", body)
        if (
            task != "net_links"
            or start == end
            or stages[start] == stages[end]
            or fields - {"load_change", start, end}
            or has(r"\bat\b")
            or len(re.findall(r"\bin\b(?! (?:each|both) states?\b)", body, _FLAGS)) != 1
        ):
            raise ValueError
        opts["to"] = stages[end]
    else:
        if has(r"\bin\b|\bstates?\b"):
            raise ValueError
        if has(r"\bat\b"):
            start = _one(rf"\bat ({_STAGE})(?=[,;.]|$)", body)[0]
        else:
            start = current
        if start not in stages or any(
            s != start
            and re.search(
                rf"\b{re.escape(s)}\b",
                re.sub(r"\binput signal\b", "", body, flags=_FLAGS),
                _FLAGS,
            )
            for s in stages
        ):
            raise ValueError
    return dict(snapshot=stages[start], **selectors(task, opts))


def compile_report(
    question: str,
    stages: Mapping[str, str],
    schema: Mapping[str, Any],
    *,
    current: str | None = None,
) -> dict[str, str] | None:
    """Propose one canonical report for a structured host. Unknowns fall back."""
    if not isinstance(question, str) or not question or len(question) > 4096:
        return None
    try:
        props = schema["properties"]
        if schema.get("type") != "object" or not isinstance(props, dict):
            return None
        fields = set(props) - {"evidence_ids"}
        from .stage_view import canonical

        if brief := canonical(question, stages, current, fields):
            return brief
        members = set(props.get("instances", {}).get("items", {}).get("properties", {}))
        # An owner aggregation never counts ports. Permit this clarification
        # only for a request about receiving instances.
        modifiers = question
        if fields.intersection({"distinct_signal_net_count", "nets"}):
            modifiers = re.sub(
                r"\bdistinct nets on (?:its output signal|those) pins\b",
                "",
                modifiers,
                flags=_FLAGS,
            )
        if "receiving_instance_count" in fields:
            modifiers = re.sub(
                r"\bexclud(?:e|ing) (?:top(?:[ -]level)? )?ports?\b",
                "",
                modifiers,
                flags=_FLAGS,
            )
        if not fields or re.search(
            r"\b(?:why|explain|impact|also|reason|diagnose|recommend|filter|omit|skip|drop|distinct nets|in region|ascending area|remove|choose|exclude (?!supply pins)|include|forbid|second worst|next worst|nm|fs|pf|ascending fanout|prefix|cause|except|ignore|instead|only|excluding (?!power/ground|the reference)|including|rerun|fresh|submit|execute|write|estimate|average|median|weighted|approximate|clock|ps|um3|euclidean|minimum|smallest|ascending order of|reverse|other|without|instead of)\b",
            modifiers,
            _FLAGS,
        ):
            return None
        if re.search(
            r"[一-鿿]|\bnot\s+(?:by|from|rank|use|with|in|ascending|descending|matching|the reference)\b",
            question,
            _FLAGS,
        ):
            return None
        if connection := _connection(question, stages, fields, current):
            return connection
        # Explicit syntax prevents a pin named INPUT or a path containing a
        # stage name from accidentally selecting a different snapshot.
        pair = re.search(
            rf"\b(?:between|across) (?:the )?(?:supplied )?({_STAGE}) and ({_STAGE}) snapshots?\b",
            question,
            _FLAGS,
        )
        if pair:
            a, b = pair.groups()
            if a == b or stages[a] == stages[b]:
                return None
            if "manhattan_displacement_um" in fields and re.search(
                r"lower.left|placement origin", question, _FLAGS
            ):
                delta = _one(rf"\b({_STAGE}) minus ({_STAGE})\b", question)
                if delta != (b, a):
                    return None
                return dict(
                    snapshot=stages[a],
                    **selectors(
                        "movement",
                        dict(name=_one(_SLOT["moving"], question)[0], to=stages[b]),
                    ),
                )
            if "master_changed_count" in fields and re.search(
                r"exact (?:native )?name", question, _FLAGS
            ):
                return dict(snapshot=stages[a], task="turnover", to=stages[b])
            return None
        stage = _one(
            rf"(?:^at\s+|^for the\s+|^using the (?:original )?|\bat\s+)({_STAGE})(?=[,;]|\s+(?:setup|hold|timing|stage|snapshot)\b|$)",
            question,
        )[0]
        if any(
            s != stage and re.search(rf"\b{re.escape(s)}\b", question) for s in stages
        ):
            return None
        return _single(question, stages[stage], fields, members)
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _path_match(question):
    name = rf'(?:{_IDENT}|"[^"\n]+")'
    return re.fullmatch(
        rf"(?:for |report |show )?(?:the |that same )?(?:(?!(?:setup|hold|max|min|exact|data) )(?P<stage>{_STAGE}) )?"
        rf"(?:exact )?(?:(?P<kind>setup|hold|max|min) )?(?:data )?path "
        rf"(?P<open>\()?(?:from )?(?P<a>{name}) *(?: to |->|→) *(?P<b>{name})(?P<close>\))?"
        rf"(?:[,;] *(?P<body>.+))?\.?",
        question.strip(),
        _FLAGS,
    )


def path_report(question, stages, schema, *, current, check, order):
    """Bind named slots only after the host certifies the exact trace contract.

    The host supplies the check, the meaning of max/min in its exporter and the
    stage sequence. It must also verify the prose and schema agree. This is
    intentionally unavailable to the general question planner.
    """
    from .path_view import sections_for

    if (
        check not in ("setup", "hold")
        or not isinstance(question, str)
        or len(question) > 4096
        or not question.isprintable()
    ):
        raise ValueError("expected one certified trace and a single check")
    prefix = _path_match(question)
    if not prefix or bool(prefix["open"]) != bool(prefix["close"]):
        return None
    stage = prefix["stage"]
    kind = (prefix["kind"] or "").lower()
    if prefix["b"].endswith((".", ":")) or (not stage and kind and kind in stages):
        return None
    if kind and {"max": "setup", "min": "hold"}.get(kind, kind) != check:
        return None
    body = prefix["body"] or ""
    if (
        re.search(
            r"\b(?:without|please|instead of|ignoring|using different|reroute|clock tree|assume|choose|modify|new|at|another|other path|recompute|native|fresh|rerun|run|execute|submit|write|also|adopt|fix|why|explain|change settings|corner|group|setup|hold|max|min|median|average|instead|only|ignore|except|last occurrence|clock path delay|ps|us|pf|nm|excluding|reverse|estimate|cause|recommend|under|threshold|compare to|filter)\b|->|→|[<>一-鿿]",
            body,
            _FLAGS,
        )
        or re.search(
            r"\b(?:for|in) (?:stage )?(?:" + "|".join(map(re.escape, stages)) + r")\b",
            body,
            _FLAGS,
        )
        or re.search(r"\bties?\b(?! (?:use |by )?first\b)", body, _FLAGS)
    ):
        return None
    all_stages = re.search(
        r"\b(?:(?:every|each|all) (?:stage|state)s?|across (?:stages|states)|per (?:stage|state))\b",
        body,
        _FLAGS,
    )
    if all_stages:
        if (
            stage
            or not isinstance(order, list)
            or not 2 <= len(order) <= 3
            or any(not isinstance(s, str) or s not in stages for s in order)
            or set(order) != set(stages)
            or len(set(order)) != len(order)
            or (current and order[-1] != current)
            or (re.search(r"final.minus.input", body, _FLAGS) and order[0] != "input")
            or re.search(r"input.minus.final|first.minus.last|revers", body, _FLAGS)
        ):
            return None
        selected = order
    else:
        if stage and current and stage != current:
            return None
        if (stage or current) not in stages or re.search(
            r"\b(?:stage|state)s?\b|minus|difference|slack change", body, _FLAGS
        ):
            return None
        selected = [stage or current]
    # Select only sections addressable by this output shape, before I/O.
    try:
        sections = sections_for(schema, len(selected))
        options = dict(
            check=check,
            startpoint=prefix["a"].strip('"'),
            endpoint=prefix["b"].strip('"'),
            sections=sections,
        )
        if len(selected) > 1:
            options["to"] = stages[selected[-1]]
        if len(selected) > 2:
            options["via"] = stages[selected[1]]
        return dict(snapshot=stages[selected[0]], **selectors("path_trace", options))
    except (ValueError, TypeError):
        return None


def _cell_history(text):
    return re.fullmatch(
        rf'compare (macro|instance) ("{_QUOTED_IDENT}"|{_IDENT}) in (both|all two|all three) (?:stages|states): '
        r"(?:bbox|bounding box), orientation, signal pin count and distinct signal net count\. "
        r"(?:report|state) whether all four facts stayed unchanged\."
        r'(?: Return \{"answer": \.\.\.\} using the supplied schema\.(?: Names must retain hierarchy and bus indices\.)?)?',
        text,
        _FLAGS,
    )


def _fresh_match(text):
    pin = rf'(?:{_IDENT}|"{_QUOTED_IDENT}")'
    return re.fullmatch(
        rf"(?:run |request )?(?:a )?fresh (?:native )?(?P<kind>max|min|setup|hold)[ -]path (?:query )?for "
        rf"(?P<a>{pin}) *(?:->|→| to ) *(?P<b>{pin}) at (?P<stage>{_STAGE})[.] "
        r"(?:this endpoint lies outside the stored [a-z0-9]+-path sample[.] )?"
        r"report startpoint/endpoint, slack, arrival, required and ordered complete data-path pin sequence[.]"
        r'(?: return \{"answer": \.\.\.\} using the supplied schema[.](?: names must retain hierarchy and bus indices[.])?)?',
        text,
        _FLAGS,
    )


def _fresh_report(match, labels, schema, current, path_check):
    from .path_view import field_schema

    stage = match["stage"]
    kind = match["kind"].lower()
    check = {"max": "setup", "min": "hold"}.get(kind, kind)
    expected = field_schema(
        "startpoint,endpoint,slack_ns,arrival_ns,required_ns,data_pin_names", 1
    )
    if (
        stage not in labels
        or current
        and stage != current
        or check != path_check
        or schema.get("type") != "object"
        or schema.get("properties") != expected["properties"]
        or set(schema) - {"type", "properties", "required", "additionalProperties"}
        or schema.get("additionalProperties", False) is not False
    ):
        return None
    required = schema.get("required", list(expected["properties"]))
    if (
        not isinstance(required, list)
        or not all(isinstance(k, str) for k in required)
        or sorted(required) != sorted(expected["properties"])
    ):
        return None
    return dict(
        task="fresh_path",
        snapshot=labels[stage],
        check=check,
        startpoint=match["a"].strip('"'),
        endpoint=match["b"].strip('"'),
        sections="pins",
    )


def checklist_report(text, labels, schema, *, current, path_check, scoped):
    """Only an ordered host checklist can supply the meaning of 'all stages'."""
    if scoped:
        if len(text) > 4096 or not text.isprintable():
            return None
        if m := _fresh_match(text):
            return _fresh_report(m, labels, schema, current, path_check)
        if m := _cell_history(text):
            props = schema.get("properties")
            order = list(labels)
            count = 3 if m[3].lower() == "all three" else 2
            if (
                len(order) != count
                or (current and order[-1] != current)
                or schema.get("type") != "object"
                or not isinstance(props, dict)
                or set(props) - {"evidence_ids"} != {"stages", "unchanged"}
            ):
                return None
            return dict(
                snapshot=order[0],
                task=m[1].lower() + "_links",
                name=m[2].strip('"'),
                to=order[-1],
                **({"via": order[1]} if count == 3 else {}),
            )
        if path_check and _path_match(text):
            return path_report(
                text,
                labels,
                schema,
                current=current,
                check=path_check,
                order=list(labels),
            )
    return compile_report(text, labels, schema, current=current)


# A checked report may be reused with different native names. Delimiters,
# surrounding prose, stages, check types, counts and units must stay literal.
_ROLES = {
    "pin_counts": ("members", ("members",)),
    "receivers": ("net", ("name",)),
    "pair": ("pair", ("name", "with_instance")),
    "nearest": ("reference", ("name",)),
    "movement": ("moving", ("name",)),
    "peak_load": ("path", ("startpoint", "endpoint")),
    "directed": ("target", ("endpoint",)),
}


def _bound_names(text, plan):
    """In scoped templates only, compare literal text outside parsed name spans."""
    if plan["task"] in ("path_trace", "fresh_path"):
        if text != text.strip():
            return None
        hit = _fresh_match(text) if plan["task"] == "fresh_path" else _path_match(text)
        slots = (("a", "startpoint"), ("b", "endpoint"))
    else:
        cell, pair = _link_match(text)
        hit = cell or pair or _cell_history(text)
        slots = ((1, "name"), (2, "with_instance")) if pair else ((2, "name"),)
    if not hit:
        return None
    fixed = dict(plan)
    words = []
    start = 0
    for group, key in slots:
        value = hit[group]
        # Keep quote boundaries literal. Embedded spaces that could swallow
        # additional instructions are not accepted as replacement slots.
        name = value.strip('"')
        pattern = _QUOTED_IDENT if value.startswith('"') else _IDENT
        if plan["task"].endswith("_links"):
            pattern = _LINK_NAME
        if name != fixed.pop(key, None) or not re.fullmatch(pattern, name, _FLAGS):
            return None
        quoted = int(value.startswith('"'))
        words.append(text[start : hit.start(group) + quoted])
        start = hit.end(group) - quoted
    words.append(text[start:])
    return tuple(words), fixed


def _region_signature(text, plan):
    # A certified rectangle may change in microns. The stage, units,
    # positive-area rule and optional "around" role remain literal.
    fixed = dict(plan)
    box = fixed.pop("bbox_um")
    hit = re.search(
        rf"\bregion ({re.escape(box)}) (?:um|µm|μm)(?: around ({_IDENT}))?,",
        text,
        _FLAGS,
    )
    if not hit or text.count(box) != 1:
        return None
    words = [text[: hit.start(1)]]
    if hit[2]:
        words.append(text[hit.end(1) : hit.start(2)])
        words.append(text[hit.end(2) :])
    else:
        words.append(text[hit.end(1) :])
    return tuple(words), fixed


def _signature(text, plan, scoped=False, vary_regions=False):
    """Separate verified role spans from the unchanged text around them."""
    task = plan["task"]
    if scoped and vary_regions and task in ("region_counts", "region_macros"):
        return _region_signature(text, plan)
    if scoped and (
        task in ("path_trace", "fresh_path")
        or task in ("macro_links", "net_links", "shared_links", "instance_links")
    ):
        return _bound_names(text, plan)
    if task not in _ROLES:
        return (text,), plan
    pattern, fields = _ROLES[task]
    hits = list(re.finditer(_SLOT[pattern], text, _FLAGS))
    if len(hits) != 1:
        return None
    hit = hits[0]
    fixed = dict(plan)
    words = []
    start = 0
    for index, key in enumerate(fields, 1):
        words.append(text[start : hit.start(index)])
        value = hit[index]
        expected = fixed.pop(key)
        if key == "members":
            names = json.loads(value)
            if names != json.loads(expected) or any(
                not re.fullmatch(_IDENT, name, _FLAGS) for name in names
            ):
                return None
            fixed["member_count"] = len(names)
        elif value != expected:
            return None
        start = hit.end(index)
    words.append(text[start:])
    return tuple(words), fixed


def match_report(
    text,
    labels,
    templates,
    *,
    current=None,
    path_check=None,
    scoped=False,
    vary_regions=False,
):
    """Require a unique approved contract. Never source names from the example."""
    if not isinstance(text, str) or not 0 < len(text) <= 4096:
        return None
    match = None
    for index, (example, schema, plan) in enumerate(templates):
        if not plan:
            continue
        if "task" not in plan:
            if plan.get("operation") not in ("instance-power", "pin-engineering"):
                continue
            from .inspections import _native_plan

            proposed = _native_plan(text, labels, current, schema, None, report=True)
            if not proposed or proposed["operation"] != plan["operation"]:
                continue
            old, new = plan["options"]["name"], proposed["options"]["name"]
            if (
                example.count(old) != 1
                or text.count(new) != 1
                or example.split(old) != text.split(new)
            ):
                continue
            if match is not None:
                return None
            match = schema, proposed, index
            continue
        signature = _signature(example, plan, scoped, vary_regions)
        if not signature or not text.startswith(signature[0][0]):
            continue
        # Check the entire new request with the original binding rules too.
        proposed = checklist_report(
            text, labels, schema, current=current, path_check=path_check, scoped=scoped
        )
        if not proposed or proposed["task"] != plan["task"]:
            continue
        if signature != _signature(text, proposed, scoped, vary_regions):
            continue
        if match is not None:
            return None
        match = schema, proposed, index
    return match
