from dataclasses import replace
from time import time

from .storage import RelayLedger, Problem, as_object, fingerprint, key, number, whole
from .exchange_intent.service import ExchangeIntentRewriter
from .relay_stops.service import RelayStopsCatalog
from .route_access.contracts import RouteAccessDemand
from .route_access.service import RouteAccessRestrictions
from .walking_recall.service import WalkingRecallFinder
from .travel_bridge.service import TravelBridgeObservations, freshness, selection_counts
from .handoff_sorting.service import HandoffSortingDeskDecision
from .pickup_pass.contracts import PickupPassBinding
from .pickup_pass.service import PickupPassReceipts



class RelayDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = RelayLedger(path)
        self.rewrite = ExchangeIntentRewriter()
        self.catalog = RelayStopsCatalog()
        self.policies = RouteAccessRestrictions(settings)
        self.finder = WalkingRecallFinder(settings)
        self.features = TravelBridgeObservations(settings)
        self.decider = HandoffSortingDeskDecision(settings)
        self.receipts = PickupPassReceipts(settings)
        self.experiments = None
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, route_pass_form):
        exchange_endpoint = self.commands.get(action)
        if exchange_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as community_register_transaction:
            return exchange_endpoint(community_register_transaction, as_object(route_pass_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as community_register_transaction:
            now = self.clock()
            return {relay_name: {'active': community_register_transaction.edition(relay_name, at=now).marker, 'head': community_register_transaction.edition(relay_name).marker}
                    for relay_name in self.streams}

    def _live(self, community_register_transaction, now):
        live = {relay_name: community_register_transaction.edition(relay_name, at=now).marker for relay_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, route_pass_form, now):
        community_register_data = as_object(route_pass_form, 'query')
        bag_limit_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'bag_count', 'from_request', 'experiment'}
        unknown = sorted(community_register_data.keys() - bag_limit_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        pickup_result = {relay_name: key(community_register_data[relay_name], relay_name) for relay_name in ('scope', 'district', 'category', 'from_request', 'experiment') if relay_name in community_register_data}
        pickup_result['request_id'] = key(community_register_data.get('request_id'), 'request_id')
        pickup_result['subject'] = key(community_register_data.get('subject', pickup_result['request_id']), 'subject')
        pickup_result['text'] = key(community_register_data.get('text'), 'text', 420)
        pickup_result['limit'] = whole(community_register_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        pickup_result['amount'] = whole(community_register_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'bag_count' in community_register_data:
            pickup_result['bag_count'] = number(community_register_data['bag_count'], 'bag_count')
        if 'at' in community_register_data:
            pickup_result['at'] = whole(community_register_data['at'], 'at', high=now)
        return pickup_result

    def search(self, route_pass_form, volunteer):
        volunteer = key(volunteer, 'actor')
        with self.ledger.transaction(writing=True) as community_register_transaction:
            now = self.clock()
            handoff_order = self._request(route_pass_form, now)
            digest = self.receipts.request_key(handoff_order)
            handoff_order.setdefault('at', now)
            live = self._live(community_register_transaction, now)
            existing = self.receipts.cached(community_register_transaction, volunteer, handoff_order['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(community_register_transaction, existing, volunteer, now, self.catalog, self.policies)
            return self.execute(community_register_transaction, volunteer, handoff_order, now, live, digest)

    def candidates_at(self, community_register_transaction, handoff_order_demand, as_of, now):
        community_register_version, relay_entries = self.catalog.at(community_register_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(community_register_transaction, handoff_order_demand.actor, relay_entries, now)
            relay_entries = tuple(item for item in relay_entries if item.leg_reference in permitted)
            if self.settings['citations']:
                segment_current = {item.leg_reference: item for item in self.catalog.at(community_register_transaction, now)[1]}
                relay_entries = tuple(item for item in relay_entries if segment_current.get(item.leg_reference) == item)
        return community_register_version, relay_entries

    def execute(self, journal, volunteer_principal, handoff_order, seen, live, digest):
        # One SQL snapshot covers every work stage, including the receipt at the end.
        instant = handoff_order['at']
        actor_request = RouteAccessDemand.read(handoff_order,volunteer_principal)
        published, relay_entries = self.candidates_at(journal, actor_request, instant, seen)
        memory = self.previous_turn(journal, volunteer_principal, handoff_order, seen, live)
        handoff_order_terms = self.rewrite.prepare(journal,handoff_order,instant,memory)
        clearance = self.policies.apply(journal,relay_entries,handoff_order_terms,actor_request,instant)
        versions = dict(zip(('catalog','lexicon','restrictions'),(published,handoff_order_terms.edition,clearance.edition)))
        results = self.finder.search(handoff_order_terms,clearance.accepted,versions)
        relevant = {card.leg_reference for card in results.matches}
        relay_candidates = tuple(filter(lambda item: item.leg_reference in relevant,clearance.accepted))
        leg_clock_signals, feature_map = self.features.at(journal,relay_candidates,instant)
        versions.update(observations=leg_clock_signals)
        route_pass_selection = self.decide_live(journal, actor_request, handoff_order, live, versions, seen, handoff_order_terms, results, relay_candidates, feature_map)
        binding = PickupPassBinding(versions,live,results.context_key)
        return self.receipts.write(journal,volunteer_principal,handoff_order,digest,handoff_order_terms,results,clearance,route_pass_selection,binding)


    def previous_turn(self, journal, reader, handoff_order, now, versions):
        relay_ref = handoff_order.get('from_request')
        if relay_ref is None:
            return ()
        cached = self.receipts.retrieve(journal,reader,relay_ref,versions)
        checked = self.receipts.recheck(journal,cached,reader,now,self.catalog,self.policies)
        if checked['as_of'] > handoff_order['at'] or checked['subject'] != handoff_order['subject']:
            raise Problem('invalid_conversation','previous turn must refer to same earlier subject',409)
        return checked['context_terms']

    def decide_live(self, community_register_transaction, handoff_order_demand, handoff_order, live, revisions, now, words, recall, relay_entries, values):
        when = handoff_order['at']
        path_events = self.receipts.history(community_register_transaction, handoff_order_demand.actor, handoff_order['subject'], when)
        trial = self.experiments
        control = trial.assignment(community_register_transaction, handoff_order, handoff_order_demand, when, now) if trial else None
        picked = self.decider.choose(relay_entries,recall.matches,values,words,handoff_order_demand,handoff_order,when,path_events,control)
        if trial and picked.lines:
            revisions['experiments'] = live['experiments']
            trial.log_display(community_register_transaction,control,picked.details['routing'],now)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        return picked

    def receipt(self, volunteer, request_id):
        with self.ledger.transaction() as community_register_transaction:
            now = self.clock()
            pickup_result = self.receipts.retrieve(community_register_transaction, volunteer, key(request_id, 'request_id'), self._live(community_register_transaction, now))
            return self.receipts.recheck(community_register_transaction, pickup_result, volunteer, now, self.catalog, self.policies)

    def feedback(self, volunteer, route_pass_form):
        with self.ledger.transaction(writing=True) as community_register_transaction:
            now = self.clock()
            return self.receipts.feedback(community_register_transaction, volunteer, route_pass_form, now, self._live(community_register_transaction, now),
                                          lambda pickup_result: self.receipts.recheck(community_register_transaction, pickup_result, volunteer, now, self.catalog, self.policies))
