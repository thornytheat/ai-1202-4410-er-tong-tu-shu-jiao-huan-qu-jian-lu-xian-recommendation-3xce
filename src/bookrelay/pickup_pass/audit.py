from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import PickupPassBinding


OUTPUT = 'pickup_routes'


def assemble(handoff_order, handoff_order_terms, relay_hits, exchange_review, route_pass, binding, lookup):
    route_pass_payload = route_pass.describe()
    picks = route_pass_payload.pop('items')
    return {'request_id': handoff_order['request_id'], 'subject': handoff_order['subject'], 'as_of': handoff_order['at'],
            OUTPUT: picks, 'outcome': route_pass_payload.pop('status'), 'details': route_pass_payload, 'eligible_count': len(exchange_review.accepted),
            'rejected': exchange_review.reasons, 'retrieval': {'channels': relay_hits.channels, 'fallback': relay_hits.reason, 'diagnostics': relay_hits.diagnostics},
            'query': {'normalized': handoff_order_terms.text, 'replacements': handoff_order_terms.replacements, 'anchors': handoff_order_terms.anchors},
            'context_terms': tuple(dict.fromkeys((*handoff_order_terms.terms, *handoff_order_terms.context_terms))),
            'referenced_receipt': handoff_order.get('from_request') if handoff_order_terms.continuation else None,
            'binding': binding.describe(), 'selection': lookup(picks, handoff_order, route_pass_payload)}


def verified(pickup_result, versions):
    route_pass_form = pickup_result['binding']
    holder = PickupPassBinding(route_pass_form['query_editions'], route_pass_form['live_editions'], route_pass_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return pickup_result


def event_target(pickup_result, item, kind):
    if kind == 'zero_results':
        if item or pickup_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in pickup_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return pickup_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(community_register_transaction, volunteer, subject, at, window, kinds, global_events):
    marks = ','.join('?' for _ in kinds)
    audience = '' if global_events else " AND principal=? AND json_extract(extra,'$.subject')=?"
    venue_args = () if global_events else (volunteer,subject)
    audit = community_register_transaction.sql.execute('SELECT kind,item_id,happened FROM actions WHERE happened>? AND happened<=? '
                           f'AND kind IN ({marks})'+audience+' ORDER BY happened DESC,action_id LIMIT 4000',
                           (max(0, at-window),at,*kinds,*venue_args))
    return tuple(map(dict,audit))


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    route_pass_chosen = Counter()
    allocated = 0
    for item in picks:
        route_pass_chosen[item['source']] += 1
        allocated += item['quantity']
    return route_pass_chosen, allocated


def outcome_view(picks, handoff_order, community_register_data):
    return {'complete_routes': len(picks) // 2, 'pickup_points': [item['district'] for item in picks if item['category'] == 'pickup'],
            'baseline_legs': [item['identifier'] for item in picks if item['signals']['reason'] is not None]}
