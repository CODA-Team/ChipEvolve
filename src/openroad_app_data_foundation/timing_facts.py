"""Associate STA paths with facts from the exact database they analysed."""
from .identity import is_query_snapshot, snapshot_identity


def timing_fact_snapshot(store, snapshot):
    def database_digests(item):
        return {r['sha256'] for r in item.get('source_artifacts', [])
                if r.get('category') == 'raw_design_database'}
    seen = set()
    while snapshot.get('run_summary', {}).get('timing_context', {}).get('parent_snapshot_id'):
        if snapshot['snapshot_id'] in seen:
            raise ValueError('timing query parent cycle')
        seen.add(snapshot['snapshot_id'])
        parent_id = snapshot['run_summary']['timing_context']['parent_snapshot_id']
        parent = store.snapshot(parent_id)
        for key in ('design_id', 'revision_id', 'run_id', 'stage'):
            if snapshot[key] != parent[key]:
                raise ValueError('timing query parent has a different ' + key)
        digests = database_digests(snapshot)
        if len(digests) != 1 or digests != database_digests(parent):
            raise ValueError('timing query and parent must cite the same original database digest')
        snapshot = parent
    if (snapshot.get('record_counts') or {}).get('entities', 0) == 0:
        digests = database_digests(snapshot)
        if len(digests) == 1:
            matches = [cand for cand in store.snapshots(run_id=snapshot['run_id'], design_id=snapshot['design_id'])
                       if cand['snapshot_id'] != snapshot['snapshot_id']
                       and not is_query_snapshot(cand)
                       and cand.get('design_id') == snapshot.get('design_id')
                       and cand.get('revision_id') == snapshot.get('revision_id')
                       and cand.get('run_id') == snapshot.get('run_id')
                       and (cand.get('record_counts') or {}).get('entities', 0) > 0
                       and database_digests(cand) == digests]
            if len(matches) == 1:
                return matches[0]
    return snapshot


def fact_source(snapshot):
    return {'snapshot': snapshot_identity(snapshot),
            'database': [r for r in snapshot.get('source_artifacts', [])
                         if r.get('category') == 'raw_design_database']}
