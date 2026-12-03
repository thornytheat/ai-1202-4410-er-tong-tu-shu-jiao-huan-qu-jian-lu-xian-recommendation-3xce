from collections import Counter, defaultdict

from ..exchange_intent.contracts import fold


def active_policy(gates, at, volunteer):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.pickup_after <= at < gate.arrives_before:
            continue
        if gate.kind == 'allow':
            volunteer_principal, role = gate.subject.split(':', 1)
            if volunteer_principal == volunteer:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(relay, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for relay_name in ('identifier', 'source', 'district', 'category'):
        relay_hits = policies.get((relay_name, getattr(relay, {'identifier': 'leg_reference', 'district': 'neighborhood', 'category': 'leg_type'}.get(relay_name, relay_name))))
        if relay_hits:
            return sorted(relay_hits)[0]
    return None


def prefilter(relay_entries, gates, handoff_order_terms, handoff_order_demand, at, settings):
    audiences, holds = active_policy(gates, at, handoff_order_demand.actor)
    reviewable = (item for item in relay_entries if audiences & set(item.volunteer_groups))
    results = []
    denied = Counter()
    checks = (lambda relay: blocked(relay, holds),
              lambda relay: structural_reason(relay,handoff_order_demand,handoff_order_terms,at),
              lambda relay: domain_reason(relay,handoff_order_demand,settings))
    for relay_record in reviewable:
        for validation in checks:
            code = validation(relay_record)
            if code:
                denied[code] += 1
                break
        else:
            results.append(relay_record)
    return tuple(results), dict(sorted(denied.items()))


def structural_reason(relay, handoff_order_demand, handoff_order_terms, at):
    if not relay.pickup_after <= at < relay.arrives_before:
        return 'window_closed'
    if handoff_order_demand.neighborhood and relay.neighborhood != handoff_order_demand.neighborhood:
        return 'district_mismatch'
    if handoff_order_demand.leg_type and relay.leg_type != handoff_order_demand.leg_type:
        return 'category_mismatch'
    if relay.bag_capacity <= 0:
        return 'no_capacity'
    source = fold(' '.join((relay.leg_reference, relay.waypoint_title, relay.wayfinding_instructions, *relay.exchange_markers)))
    if handoff_order_terms.anchors and not all(anchor in source for anchor in handoff_order_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in handoff_order_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(relay, handoff_order_demand, settings):
    if 'pedestrian_barrier' in relay.access_obstacles:
        return 'walking_leg_closed'
    if handoff_order_demand.maximum_bags is not None and relay.maximum_bags < handoff_order_demand.maximum_bags:
        return 'locker_bag_limit'
    return None
