from .history import freshness, partition_observations, reconcile, select, selection_counts


class TravelBridgeObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, community_register_transaction, route_pass_form):
        latest = community_register_transaction.edition('observations')
        community_register_rows, route_pass_rejects = reconcile(latest.value or (), route_pass_form.get('rows'))
        actual = community_register_transaction.append('observations', route_pass_form.get('expected_generation'), route_pass_form.get('effective_at'), community_register_rows)
        return {'edition': actual.marker, 'stored': len(community_register_rows), 'rejected': route_pass_rejects}

    def at(self, community_register_transaction, relay_entries, as_of):
        community_register_version = community_register_transaction.edition('observations',at=as_of)
        community_register_history = partition_observations(community_register_version,relay_entries)
        present = {}
        for bag_limit_target in relay_entries:
            relay_reference = bag_limit_target.leg_reference
            present[relay_reference] = select(community_register_history[relay_reference],as_of,bag_limit_target.scheduled_leg_seconds,self.settings)
        return community_register_version.marker,present
