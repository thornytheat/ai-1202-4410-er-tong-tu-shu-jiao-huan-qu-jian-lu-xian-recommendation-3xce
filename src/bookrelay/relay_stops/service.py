from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class RelayStopsCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, community_register_transaction, route_pass_form):
        relay_candidate = dict(draft=key(route_pass_form.get('draft'),'draft'),
                         base=whole(route_pass_form.get('expected_generation'),'expected_generation'))
        revision = relay_candidate['base']
        community_register_version = community_register_transaction.edition('catalog',generation=revision)
        if revision > 0 and community_register_version.generation == 0:
            raise Problem('unknown_generation',str(revision),404)
        segment_current = community_register_transaction.edition('catalog')
        if revision != segment_current.generation:
            try:
                community_register_transaction.prepared(relay_candidate['draft'])
            except Problem as failure:
                if failure.code == 'draft_missing':
                    raise Problem('stale_generation',f'catalog head is {segment_current.generation}',409) from None
                raise
        new_value, failures, applied = consolidate(route_pass_form.get('changes'),community_register_version.value or {})
        community_register_transaction.draft(relay_candidate['draft'],revision,dict(snapshot=new_value,refused=failures,updates=applied))
        return relay_candidate | {'updated':applied,'rejected':failures}

    def publish(self, community_register_transaction, route_pass_form):
        relay_ref = key(route_pass_form.get('draft'),'draft')
        valid_from = whole(route_pass_form.get('effective_at'),'effective_at')
        baseline, queued, confirmed = community_register_transaction.prepared(relay_ref)
        if confirmed is not None:
            committed = community_register_transaction.edition('catalog',generation=confirmed)
            same_schedule = committed.starts == valid_from
            if not same_schedule:
                raise Problem('publication_conflict',relay_ref,409)
            return {'draft':relay_ref,'edition':committed.marker}
        changes = queued['updates']
        if len(changes) == 0:
            raise Problem('no_catalog_changes','catalog checkpoint must advance to publish',409)
        stamped = community_register_transaction.append('catalog',baseline,valid_from,queued['snapshot'])
        community_register_transaction.mark_promoted(relay_ref,stamped.generation)
        return {'draft':relay_ref,'edition':stamped.marker}

    def restore(self, community_register_transaction, route_pass_form):
        desired = whole(route_pass_form.get('target_generation'), 'target_generation', 1)
        baseline = community_register_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = community_register_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        community_register_edition = community_register_transaction.append('catalog', route_pass_form.get('expected_generation'), route_pass_form.get('effective_at'), head)
        return {'restored_from': desired, 'edition': community_register_edition.marker}

    def at(self, community_register_transaction, at):
        community_register_version = community_register_transaction.edition('catalog', at=at)
        return community_register_version.marker, self.snapshots.load(community_register_version)
