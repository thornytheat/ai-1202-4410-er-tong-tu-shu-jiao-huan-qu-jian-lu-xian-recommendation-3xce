from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import HandoffSortingDecision, HandoffSortingLine


def ordered(relay_candidates, penalty):
    return sorted(relay_candidates, key=lambda item: (*penalty(item), -item.match.relevance, item.leg_reference))


def allocate(relay_candidates, limit, amount, reason):
    remaining = amount
    accepted = []
    for relay_candidate in relay_candidates:
        allocated = min(remaining, relay_candidate.entry.bag_capacity)
        if allocated > 0:
            accepted.append(HandoffSortingLine(relay_candidate, allocated, reason))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(waypoint_records, limit, quantity, why):
    return tuple(HandoffSortingLine(item, quantity, why) for item in waypoint_records[:limit])


def diversify(waypoint_records, limit, per_group, attribute, penalty):
    remaining = list(waypoint_records)
    used = Counter()
    route_pass_issued = []
    while remaining and len(route_pass_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.leg_reference))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        route_pass_issued.append(choice)
    return route_pass_issued, dict(used)


def plan(relay_candidates, view, settings):
    if not relay_candidates:
        return HandoffSortingDecision(reasons={'no_candidates': 1})
    return decide(relay_candidates, view, settings)


def decide(relay_candidates, view, settings):
    routes = {}
    for item in relay_candidates:
        routes.setdefault(item.entry.route_family, []).append(item)
    completed = []
    for route, legs in sorted(routes.items()):
        if not {'pickup', 'handoff'} <= {leg.entry.leg_type for leg in legs}:
            continue
        first = min((leg for leg in legs if leg.entry.leg_type == 'pickup'), key=lambda leg: (leg.feature.value, leg.leg_reference))
        second = min((leg for leg in legs if leg.entry.leg_type == 'handoff'), key=lambda leg: (leg.feature.value, leg.leg_reference))
        if min(first.entry.bag_capacity, second.entry.bag_capacity) < view.demand.amount:
            continue
        seconds = first.feature.value + second.feature.value
        seconds += settings['fallback_seconds'] * sum(leg.feature.reason is not None for leg in (first, second))
        if view.at + seconds >= min(first.entry.arrives_before, second.entry.arrives_before):
            continue
        completed.append((seconds, route, first, second))
    completed.sort(key=lambda pair: pair[:2])
    limited = completed[:max(1, view.limit // 2)] if view.limit >= 2 else []
    steps = tuple(HandoffSortingLine(leg, view.demand.amount, 'verified_relay_leg') for _, _, *legs in limited for leg in legs)
    times = [{'route': route, 'travel_seconds': seconds} for seconds, route, _, _ in limited]
    return HandoffSortingDecision(steps, 'relay_connected' if steps else 'missing_relay_link',
                    reasons={'incomplete_or_expiring_route': len(routes) - len(completed)}, details={'journeys': times})


def explain(plan, relay_candidates, view):
    leftovers = {leg.leg_reference for leg in relay_candidates}
    checks = {}
    for step in plan.lines:
        leg = step.candidate
        leftovers.discard(leg.leg_reference)
        checks.setdefault(leg.entry.route_family,{})[leg.entry.leg_type] = {'point':leg.leg_reference,'seconds':leg.feature.value}
    return {'handoff_path':checks,'stops_without_selected_pair':sorted(leftovers)}
