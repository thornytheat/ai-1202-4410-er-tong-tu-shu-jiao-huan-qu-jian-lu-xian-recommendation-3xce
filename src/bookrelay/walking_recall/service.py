from ..storage import fingerprint
from .contracts import WalkingRecallMatch, WalkingRecallRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class WalkingRecallFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, handoff_order_terms, relay_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*handoff_order_terms.terms, *handoff_order_terms.context_terms)))
        support = [relay.leg_reference for relay in relay_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not relay_entries:
            return WalkingRecallRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(relay_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(handoff_order_terms, relay_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'part_tokens': extra}
        if handoff_order_terms.context_terms and not set(handoff_order_terms.context_terms) <= set(handoff_order_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, handoff_order_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, handoff_order_terms, relay_entries)

    def combine(self, channels, bag_limit_permitted, index, cue, context, head, handoff_order_terms, relay_entries):
        community_register_rows = fused(channels, bag_limit_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, community_register_rows)
        picks = []
        for relay_reference, values in community_register_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(WalkingRecallMatch(relay_reference, tuple(sorted(values.items())), relevance, portion.get(relay_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.leg_reference))
        route_pass_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(community_register_rows, channels)
        return WalkingRecallRetrieval(route_pass_issued, context, counts, None if route_pass_issued else 'no_relevant_terms',
                         inspect(handoff_order_terms,index,route_pass_issued,relay_entries) | {'title_matches':hit_spans(relay_entries,route_pass_issued,cue)})
