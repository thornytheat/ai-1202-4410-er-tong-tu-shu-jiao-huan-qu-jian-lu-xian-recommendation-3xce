from collections import defaultdict
from unicodedata import category

from .contracts import ExchangeIntentLexeme, fold


def tokenize(text):
    import re

    normalized = []
    locations = []
    left = 0
    for index in range(1,len(text)+1):
        if index != len(text) and (category(text[index]).startswith('M') or text[index] == '\u200d'):
            continue
        converted = fold(text[left:index])
        normalized.append(converted)
        locations.extend([(left,index)] * len(converted))
        left = index
    terms = []
    for group in re.finditer(r'[a-z0-9]+|[^a-z0-9]', ''.join(normalized)):
        label = group.group()
        if label.isalnum() or category(label[0])[0]=='S':
            terms.append(ExchangeIntentLexeme(label,locations[group.start()][0],locations[group.end()-1][1]))
    return tuple(terms)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    indices = defaultdict(set)
    for offset, fragment in enumerate(tokens):
        indices[fragment.text].add(offset)
    results = defaultdict(list)
    for phrase in rules:
        words = token_values(phrase.source)
        if not words:
            continue
        relay_candidates = set.intersection(*(set(i-offset for i in indices[word]) for offset,word in enumerate(words)))
        for left in sorted(relay_candidates):
            end = left + len(words)
            if left and tokens[left-1].end > tokens[left].start:
                continue
            if end < len(tokens) and tokens[end-1].end > tokens[end].start:
                continue
            results[left].append((end,phrase))
    return results


def compile_rules(community_register_rows):
    active = {}
    for rule in community_register_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Resolve names at their trailing qualifier, avoiding overlapping shorter labels."""
    by_end = defaultdict(list)
    for start, possible in match_table(tokens, rules).items():
        for end, rule in possible:
            by_end[end].append((start, rule))
    pickup_result = []
    right = len(tokens)
    while right:
        if not by_end.get(right):
            right -= 1
            continue
        left, alias = sorted(by_end[right], key=lambda pair: (pair[0], -pair[1].priority, pair[1].target))[0]
        pickup_result.append((tokens[left].start, tokens[right-1].end, alias.target))
        right = left
    return list(reversed(pickup_result))
