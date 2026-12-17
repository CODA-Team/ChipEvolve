"""Choose repeated adverse segments by additional distinct paths."""

from __future__ import annotations

import heapq
from collections import defaultdict


def select(ranked, groups, regressions, limit):
    """Return selected original ranks, exclusive assignments and coverage bounds.

    A segment whose paths are a subset of a higher-ranked segment cannot
    improve coverage over that earlier segment. Each path belongs to the
    first chosen segment containing it, even when the evidence overlaps.
    """
    memberships = defaultdict(list)
    candidates = {}
    top = set()
    for i, (_, _, key) in enumerate(ranked):
        paths = groups[key].keys()
        if i < limit:
            top.update(paths)
        # Check containment only among supersets of a least frequent member.
        possible = min((memberships[p] for p in paths), key=len)
        if any(paths <= candidates[j] for j in possible):
            continue
        candidates[i] = paths
        for pid in paths:
            memberships[pid].append(i)

    # The union cannot exceed the sum of the largest remaining set sizes.
    # Replacement of any discarded subset never requires an extra slot.
    upper = min(
        len(memberships), sum(len(candidates[i]) for i in list(candidates)[:limit])
    )
    gain = {i: len(paths) for i, paths in candidates.items()}
    queue = [(-n, i) for i, n in gain.items()]
    heapq.heapify(queue)
    selected = {}
    covered = set()
    while queue and len(selected) < limit:
        negative, i = heapq.heappop(queue)
        if not gain[i]:
            continue
        if -negative != gain[i]:
            heapq.heappush(queue, (-gain[i], i))
            continue
        fresh = candidates[i] - covered
        selected[i] = sorted(fresh)
        covered.update(fresh)
        for pid in fresh:
            for j in memberships[pid]:
                gain[j] -= 1

    # Greedy is not a general maximum-coverage solver. Never regress from
    # the original frequency ranking, and certify only a tight bound.
    method = "marginal"
    if len(covered) < len(top):
        method = "frequency"
        selected.clear()
        covered.clear()
        for i, (_, _, key) in enumerate(ranked[:limit]):
            if fresh := groups[key].keys() - covered:
                selected[i] = sorted(fresh)
                covered.update(fresh)

    return selected, dict(
        method=method,
        top_covered=len(top),
        coverable=len(memberships),
        covered=len(covered),
        upper_bound=upper,
        proven_optimal=len(covered) == upper,
        uncovered=[
            dict(
                path_id=pid,
                delta_ps=regressions[pid],
                reason="budget" if pid in memberships else "no_repeated_segment",
            )
            for pid in sorted(
                regressions.keys() - covered, key=lambda k: (regressions[k], k)
            )
        ],
    )
