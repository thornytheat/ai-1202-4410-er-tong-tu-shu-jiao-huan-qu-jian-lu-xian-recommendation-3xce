from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import RelayStopsChange, RelayStopsEntry


def change_feed(community_register_rows):
    accepted = defaultdict(list)
    route_pass_rejects = []
    for line, raw in enumerate(many(community_register_rows, 'changes'), 1):
        try:
            community_register_row = as_object(raw, 'change')
            relay_reference = key(community_register_row.get('identifier'), 'identifier')
            operation = community_register_row.get('operation')
            sequence = whole(community_register_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            relay = RelayStopsEntry.read(community_register_row) if operation == 'upsert' else None
            accepted[relay_reference].append(RelayStopsChange(line, relay_reference, sequence, relay))
        except Problem as error:
            route_pass_rejects.append({'row': line, 'reason': error.code})
    return accepted, route_pass_rejects


def consolidate(community_register_rows, community_register_previous):
    from ..storage import fingerprint

    changes, errors = change_feed(community_register_rows)
    proposals = {}
    for relay_reference, mutations in changes.items():
        momentum = max(item.sequence for item in mutations)
        actionable = {item.row: asdict(item.entry) if item.entry else None
                      for item in mutations if item.sequence == momentum}
        fingerprints = {fingerprint(community_register_data) for community_register_data in actionable.values()}
        if len(fingerprints) != 1:
            errors.extend({'row': position, 'reason': 'conflicting_change'} for position in actionable)
            continue
        accepted_at = min(actionable)
        route_pass_payload = actionable[accepted_at]
        known = community_register_previous.get(relay_reference)
        if known is None or momentum > known['sequence']:
            proposals[relay_reference] = {'sequence': momentum, 'entry': route_pass_payload}
        elif momentum != known['sequence'] or fingerprint(route_pass_payload) not in {fingerprint(known['entry'])}:
            errors.append({'row': accepted_at, 'reason': 'stale_row_sequence'})
    return community_register_previous | proposals, sorted(errors, key=lambda issue: issue['row']), sorted(proposals)


def restore_heads(prior, latest):
    restored = {}
    for relay_reference in sorted(prior.keys() | latest.keys()):
        present = latest.get(relay_reference, {'sequence': 0, 'entry': None})
        historical = prior.get(relay_reference, {'sequence': 0, 'entry': None})
        # Feed sequence is monotone even when the visible content is restored.
        restored[relay_reference] = {'sequence': max(present['sequence'], historical['sequence']),
                                'entry': historical['entry']}
    return restored


def visible_entries(community_register_version):
    source = community_register_version.value or {}
    return tuple(RelayStopsEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
