from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import RouteAccessGate, RouteAccessReview
from .eligibility import prefilter


def compiled_gates(community_register_rows):
    warnings = []
    parsed = []
    for position, community_register_row in enumerate(many(community_register_rows, 'rules'), 1):
        try:
            gate = RouteAccessGate.read(community_register_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    from dataclasses import replace

    rules = {}
    for item in parsed:
        signature = item.kind,item.selector,item.subject,item.reason
        rules.setdefault(signature, []).append(item)
    pickup_result = []
    for _, similar in sorted(rules.items()):
        last = None
        for path_detail in sorted(similar, key=lambda relay_record:(relay_record.pickup_after, -relay_record.arrives_before)):
            if last is None or last.arrives_before < path_detail.pickup_after:
                pickup_result.append(path_detail)
            elif path_detail.arrives_before > last.arrives_before:
                pickup_result[-1] = replace(last,arrives_before=path_detail.arrives_before)
            last = pickup_result[-1]
    return pickup_result,warnings



class RouteAccessRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, community_register_transaction, route_pass_form):
        rules = route_pass_form.get('rules')
        parsed, route_pass_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if route_pass_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {route_pass_rejects}')
        community_register_edition = community_register_transaction.append('restrictions', route_pass_form.get('expected_generation'), route_pass_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': community_register_edition.marker, 'rules': len(parsed), 'rejected': route_pass_rejects}

    def apply(self, community_register_transaction, relay_entries, handoff_order_terms, handoff_order_demand, at):
        community_register_edition = community_register_transaction.edition('restrictions', at=at)
        gates = tuple(RouteAccessGate(**rule) for rule in community_register_edition.value or ())
        route_pass_issued, route_pass_rejects = prefilter(relay_entries, gates, handoff_order_terms, handoff_order_demand, at, self.settings)
        return RouteAccessReview(route_pass_issued, route_pass_rejects, community_register_edition.marker)

    def covers(self, community_register_transaction, volunteer_principal, relay_entries, at):
        from .eligibility import active_policy, blocked

        stored = community_register_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(RouteAccessGate(**community_register_row) for community_register_row in stored.value or ()), at, volunteer_principal)
        return {relay.leg_reference for relay in relay_entries if relay.pickup_after <= at < relay.arrives_before and
                grants.intersection(relay.volunteer_groups) and not blocked(relay, suspended)}
