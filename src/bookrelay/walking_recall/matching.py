from collections import Counter, defaultdict
from math import log1p

from ..exchange_intent.contracts import fold
from ..exchange_intent.service import token_values


def term_field(relay):
    found = Counter(token_values(relay.wayfinding_instructions))
    for term, weight in Counter(token_values(relay.waypoint_title)).items():
        found[term] += 3 * weight
    for tag in relay.exchange_markers:
        found.update(token_values(tag))
    return found


def reversed_fields(relay_entries):
    lengths = {}
    postings = defaultdict(dict)
    for relay in relay_entries:
        counts = term_field(relay)
        lengths[relay.leg_reference] = sum(counts.values())
        for term, count in counts.items():
            postings[term][relay.leg_reference] = count
    return postings, lengths


def lexical(postings, lengths, terms):
    if not lengths:
        return {}
    average = sum(lengths.values()) / len(lengths)
    if not average:
        return {}
    results = defaultdict(float)
    for word in sorted(set(terms)):
        docs = postings.get(word, {})
        idf = log1p((len(lengths) - len(docs) + 0.5) / (len(docs) + 0.5))
        for relay_reference, count in docs.items():
            norm = 1.4 * (0.3 + 0.7 * lengths[relay_reference] / average)
            results[relay_reference] += idf * (count * 2.4) / (count + norm)
    return dict(results)


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(relay_reference for word in term_set for relay_reference in postings.get(word, {}))
    return {relay_reference: hits[relay_reference] / len(term_set) for relay_reference in identifiers}


def fused(channels, bag_limit_permitted, base, limit):
    from bisect import bisect_right
    from .contracts import valid_scores

    combined = {}
    for relay_name, sequence in channels.items():
        values = valid_scores(sequence, bag_limit_permitted)
        cumulative = sorted(values.values())
        for relay_ref, confidence in values.items():
            order = len(cumulative) - bisect_right(cumulative, confidence) + 1
            if order <= limit:
                combined.setdefault(relay_ref, {})[relay_name] = 1.0 / (base + order)
    return combined


def secondary(handoff_order_terms, relay_entries, cue):
    wanted = {token for token in cue if len(token) >= 2}
    relay_hits = {}
    for relay in relay_entries:
        labels = set(token_values(' '.join((relay.waypoint_title, relay.leg_reference, *relay.exchange_markers))))
        exact = wanted & labels
        extension = {term for term in wanted - exact if any(label.startswith(term) for label in labels)}
        if exact or extension:
            relay_hits[relay.leg_reference] = 3 * len(exact) + len(extension)
    return relay_hits

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(relay_entries, edition_key):
    return reversed_fields(relay_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(handoff_order_terms, index, relay_ranked, documents):
    found = {relay_record.leg_reference for relay_record in relay_ranked}
    routes = defaultdict(set)
    for stop in documents:
        if stop.leg_reference in found:
            routes[stop.route_family].add(stop.leg_type)
    complete = [route for route, legs in routes.items() if {'pickup','handoff'} <= legs]
    gaps = {route:sorted({'pickup','handoff'}-legs) for route,legs in routes.items() if route not in complete}
    return {'paired_routes':sorted(complete),'missing_leg_by_route':gaps}

def hit_spans(documents, relay_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..exchange_intent.service import tokenize

    by_ref = {community_register_edition.leg_reference:community_register_edition for community_register_edition in documents}
    words = set(cue)
    pickup_result = {}
    for hit in relay_ranked:
        title = by_ref[hit.leg_reference].waypoint_title
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            pickup_result[hit.leg_reference] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return pickup_result
