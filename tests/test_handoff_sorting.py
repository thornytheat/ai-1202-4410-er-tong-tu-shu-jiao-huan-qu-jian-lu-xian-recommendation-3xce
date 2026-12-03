from dataclasses import replace
import unittest

from bookrelay.fixtures import load_scenario, load_settings
from bookrelay.relay_stops.contracts import RelayStopsEntry
from bookrelay.route_access.contracts import RouteAccessDemand
from bookrelay.exchange_intent.contracts import ExchangeIntentInquiry
from bookrelay.exchange_intent.service import token_values
from bookrelay.travel_bridge.contracts import TravelBridgeFeature
from bookrelay.walking_recall.contracts import WalkingRecallMatch
from bookrelay.handoff_sorting.contracts import HandoffSortingCandidate, HandoffSortingDecisionInput
from bookrelay.handoff_sorting.selection import plan


class TestDecision(unittest.TestCase):
    def setUp(self):
        self.settings = load_settings()
        scenario = load_scenario()
        rows = scenario['catalog']['changes'][:3]
        self.candidates = tuple(HandoffSortingCandidate(RelayStopsEntry.read(row), WalkingRecallMatch(row['identifier'],(),0.17,0.85),
                                          TravelBridgeFeature(value,'live',0,None))
                                for row, value in zip(rows, (235, 310, 280)))
        first = scenario['query']
        terms = token_values('童书交换')
        self.view = HandoffSortingDecisionInput(ExchangeIntentInquiry('童书交换', terms, (), (), (), (), {}), RouteAccessDemand.read(first,'reader'),
                                  first['at'],first['limit'],first['subject'],first['request_id'],(),{})

    def decide(self, candidates=None, view=None):
        return plan(self.candidates if candidates is None else candidates, view or self.view, self.settings)

    def test_empty_candidates_have_typed_reason(self):
        self.assertEqual(self.decide(()).reasons, {'no_candidates':1})

    def test_online_business_outcome_from_measured_inputs(self):
        result = self.decide()
        self.assertEqual(result.status, 'relay_connected')
        self.assertTrue(result.lines)
        supplied = {item.leg_reference:item.entry.bag_capacity for item in self.candidates}
        self.assertTrue(all(0 < item.quantity <= supplied[item.candidate.leg_reference] for item in result.lines))

    def test_optional_order_is_deterministic(self):
        result = self.decide()
        backwards = self.decide(tuple(reversed(self.candidates)))
        self.assertEqual(backwards, result)

    def test_display_budget_caps_recommendations(self):
        result = self.decide(view=replace(self.view,limit=1))
        self.assertLessEqual(len(result.lines),1)

    def test_domain_edge_changes_actual_recommendation(self):
        base = self.decide()
        changed = (self.candidates[0], self.candidates[1],)
        late = replace(changed[1],feature=replace(changed[1].feature,reason='expired_observation'))
        self.assertFalse(self.decide(changed[:1]).lines)
        self.assertEqual(self.decide((changed[0],late)).details['journeys'][0]['travel_seconds'],
                         base.details['journeys'][0]['travel_seconds'] + self.settings['fallback_seconds'])

    def test_explanation_tracks_the_returned_items(self):
        result = self.decide()
        documents = result.describe()['items']
        observed = {item.leg_reference:item.feature.value for item in self.candidates}
        for item in documents:
            self.assertEqual(item['signals']['value'], observed[item['identifier']])
            self.assertTrue(item['reason'])
