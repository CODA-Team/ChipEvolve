"""Validate comparison scope, counts and signed picosecond balances on replay."""

import math


def _balances(row, check):
    d = row["delta_ps"]
    sign = 1 if check == "setup" else -1

    def close(value, *terms):
        return math.isclose(value, math.fsum(terms), rel_tol=1e-10, abs_tol=1e-8)

    return (
        row["check"] == check
        and d["slack"] < 0
        and close(row["after_ps"], row["before_ps"], d["slack"])
        and close(
            d["slack"], sign * d["required"], -sign * d["arrival"], d["slack_residual"]
        )
        and close(d["arrival"], d["first"], d["cell"], d["wire"], d["arrival_residual"])
    )


def verified(data, query):
    if query["task"] != "timing_regressions":
        return True
    answer = data["answer"]
    if data["missing_fields"]:
        return not answer
    proof = data["proof"]
    kind = query.get("check", "both")
    expected = {"setup", "hold"} if kind == "both" else {kind}
    if set(answer["checks"]) != expected or answer["from_stage"] == answer["to_stage"]:
        return False
    sides = {
        "before": (data["snapshot_id"], answer["from_stage"]),
        "after": (query["to"], answer["to_stage"]),
    }
    if data["snapshot_id"] == query["to"]:
        return False
    for label, entry in proof.items():
        origin = entry["snapshot"]
        if (
            (origin["snapshot_id"], origin["stage"]) != sides[label.split(".")[0]]
            or not entry["sources"]
            or any(
                not origin[k] or origin[k] != data["scope"][k]
                for k in ("design_id", "revision_id", "run_id")
            )
        ):
            return False
    for i, side in enumerate(sides):
        sample = proof[side + ".sample"]
        context = proof[side + ".inputs"]["conditions"]
        if any(
            answer["conditions"][i][k] != context[k]
            for k in ("ideal_clocks", "parasitic_mode")
        ) or sample["count"] != sum(
            r[side]["count"] for r in answer["checks"].values()
        ):
            return False
    for check, r in answer["checks"].items():
        n = r["paired"]
        rows = r["regressions"]
        new = r["worst_new_negative"]
        if (
            n < 0
            or (n == 0 and query.get("coverage") != "negative")
            or sum(r[k] for k in ("improved", "worsened", "unchanged")) != n
            or not 0 <= r["newly_negative"] <= r["worsened"]
            or len(rows) != min(int(query.get("limit", "1")), r["worsened"])
            or any(
                a["delta_ps"]["slack"] > b["delta_ps"]["slack"]
                for a, b in zip(rows, rows[1:])
            )
            or (new is not None) != (r["newly_negative"] > 0)
        ):
            return False
        for side in sides:
            stats = r[side]
            gaps = proof[side + ".sample"]["negative_gaps"][check]
            if (
                n + sum(stats["unpaired"].values()) != stats["count"]
                or len(gaps) != stats["unmatched_negative"]
                or not len(gaps) <= stats["negative"] <= stats["count"]
                or len({g["path_id"] for g in gaps}) != len(gaps)
                or any(
                    g["check"] != check
                    or g["slack_ps"] >= 0
                    or g["reason"]
                    not in ("ambiguous", "different_context", "absent_endpoints")
                    or not all(
                        isinstance(g[k], str) and g[k].strip()
                        for k in ("startpoint", "endpoint", "path_id")
                    )
                    for g in gaps
                )
            ):
                return False
        if new is not None:
            if not new["after_ps"] < 0 <= new["before_ps"]:
                return False
            if new not in rows:
                rows = [*rows, new]
        for j, row in enumerate(rows):
            if not _balances(row, check) or any(
                not proof[f"{s}.{check}.{j}"]["sequence_sha256"] for s in sides
            ):
                return False
    return True
