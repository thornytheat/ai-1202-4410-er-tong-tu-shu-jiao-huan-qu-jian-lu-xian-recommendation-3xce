from math import isfinite

from ..storage import Problem
from .contracts import HandoffSortingCandidate, HandoffSortingDecisionInput
from .selection import explain, plan


class HandoffSortingDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, relay_entries, relay_hits, leg_clock_signals, inquiry, handoff_order_demand, handoff_order, at, path_events, control=None):
        by_identifier = {relay.leg_reference: relay for relay in relay_entries}
        relay_candidates = []
        for match in relay_hits:
            item = by_identifier.get(match.leg_reference)
            leg_clock_feature = leg_clock_signals.get(match.leg_reference)
            if item is None or leg_clock_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            relay_candidates.append(HandoffSortingCandidate(item, match, leg_clock_feature))
        environment = HandoffSortingDecisionInput(inquiry, handoff_order_demand, at, handoff_order['limit'], handoff_order['subject'],
                                    handoff_order['request_id'], tuple(path_events), control or {})
        route_pass_selection = plan(tuple(relay_candidates), environment, self.settings)
        self.validate(route_pass_selection, by_identifier, environment)
        route_pass_selection.details['allocation_notes'] = explain(route_pass_selection, relay_candidates, environment)
        return route_pass_selection

    def validate(self, plan_result, indexed, handoff_order):
        encountered = {}
        for line in plan_result.lines:
            relay_candidate = line.candidate
            item = relay_candidate.leg_reference
            if item in encountered or len(encountered) >= handoff_order.limit:
                raise Problem('invalid_selection_count','too many recommendations',409)
            if not (0 < line.quantity <= indexed[item].bag_capacity and isfinite(relay_candidate.feature.value)):
                raise Problem('invalid_selection_quantity','quantity exceeds catalog',409)
            encountered[item] = line.quantity
        if self.settings.get('collective_amount') and handoff_order.demand.amount < sum(encountered.values()):
            raise Problem('invalid_selection_quantity','suggested units exceed requested units',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.leg_reference for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            relay_ref = span['identifier']
            relay = indexed.get(relay_ref)
            if relay is None or relay.wayfinding_instructions[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(relay_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
