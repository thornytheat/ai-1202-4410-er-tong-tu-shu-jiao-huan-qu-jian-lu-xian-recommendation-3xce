from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, TravelBridgeFeature, TravelBridgeObservation


def reconcile(existing, supplied):
    community_register_rows = {item.unique_key: item for item in (TravelBridgeObservation(**raw) for raw in existing)}
    retired = []
    grouped = defaultdict(list)
    for line, raw in enumerate(many(supplied, 'rows'), 1):
        try:
            leg_clock_sample = TravelBridgeObservation.read(raw)
            grouped[leg_clock_sample.unique_key].append((line, leg_clock_sample))
        except Problem as error:
            retired.append({'row': line, 'reason': error.code})
    for relay_reference, group in grouped.items():
        first = group[0][1]
        existing_row = community_register_rows.get(relay_reference)
        if (existing_row and existing_row != first) or any(item != first for _, item in group[1:]):
            retired.extend({'row': line, 'reason': 'conflicting_observation'} for line, _ in group)
            continue
        community_register_rows[relay_reference] = first
    return [asdict(community_register_rows[relay_reference]) for relay_reference in sorted(community_register_rows)], sorted(retired, key=lambda x: x['row'])


def normalized(community_register_row, settings):
    if community_register_row.schema == 2 and community_register_row.unit == CURRENT:
        leg_clock_value = community_register_row.value
    elif community_register_row.schema == 1 and community_register_row.unit == LEGACY:
        leg_clock_value = community_register_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= leg_clock_value <= settings['signal_max']:
        return None
    return round(leg_clock_value, 8)


def select(community_register_history, at, leg_clock_baseline, settings):
    reverse = sorted(community_register_history, key=lambda community_register_row: -community_register_row.sampled)
    reasons = {'no_observation_as_of': 0, 'expired_observation': 0, 'incompatible_schema': 0}
    ready = []
    for leg_clock_value in reverse:
        if leg_clock_value.received > at or leg_clock_value.sampled > at:
            reasons['no_observation_as_of'] += 1
        elif leg_clock_value.sampled <= at - settings['feature_ttl']:
            reasons['expired_observation'] += 1
        else:
            measure = normalized(leg_clock_value, settings)
            if measure is None:
                reasons['incompatible_schema'] += 1
            else:
                ready.append((leg_clock_value, measure))
    if ready:
        return live_feature(ready, at, settings)
    failure = next((tag for tag in reversed(reasons) if reasons[tag]), 'no_observation_as_of')
    return TravelBridgeFeature(leg_clock_baseline, 'baseline', None, failure)


def live_feature(usable, at, settings):
    authority = settings['preferred_observer']
    community_register_row, leg_clock_value = max(usable, key=lambda item: (item[0].origin == authority, item[0].sampled,
                                                item[0].schema, item[0].received, item[0].origin))
    label = 'registered_origin' if community_register_row.origin == authority else 'other_origin'
    return TravelBridgeFeature(leg_clock_value, label, at - community_register_row.sampled, None, ((community_register_row.origin, community_register_row.sampled),))


def partition_observations(community_register_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    relay_candidates = {relay.leg_reference: [] for relay in requested}
    for snapshot in community_register_version.value or ():
        relay_ref = snapshot['leg_reference']
        if relay_ref in relay_candidates:
            relay_candidates[relay_ref].append(TravelBridgeObservation(**snapshot))
    return relay_candidates


def selection_counts(leg_clock_signals):
    active = {key: leg_clock_feature for key, leg_clock_feature in leg_clock_signals.items() if leg_clock_feature.reason is None}
    unavailable = [key for key in sorted(leg_clock_signals) if key not in active]
    report = {'uses_dispatch_buffer': unavailable}
    report['route_leg_seconds'] = {relay_ref: item.value for relay_ref, item in sorted(active.items())}
    report['source_sample_counts'] = {
        key: len(leg_clock_feature.observations) for key,leg_clock_feature in active.items()
    }
    summary = {'current_seconds':0,'baseline_seconds':0}
    for sample in leg_clock_signals.values():
        kind = 'current_seconds' if sample.reason is None else 'baseline_seconds'
        summary[kind] += round(sample.value)
    report['segment_travel_budgets'] = summary
    report['maximum_measured_detour_seconds'] = max((obs.value for obs in active.values()),default=None)
    report['stops_pending_measurement'] = len(leg_clock_signals) - len(active)
    return report


def freshness(leg_clock_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(leg_clock_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}
