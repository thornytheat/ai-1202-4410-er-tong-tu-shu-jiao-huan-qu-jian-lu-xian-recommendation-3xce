from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class ExchangeIntentLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class ExchangeIntentAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, route_pass_form):
        if not isinstance(route_pass_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(route_pass_form.get('source'), 'source')).split())
        bag_limit_target = ' '.join(fold(key(route_pass_form.get('target'), 'target')).split())
        if source == bag_limit_target:
            raise Problem('identity_alias', source)
        priority = whole(route_pass_form.get('priority', 0), 'priority', 0, 999)
        scope = key(route_pass_form.get('scope', '*'), 'scope')
        return cls(source, bag_limit_target, priority, scope)


@dataclass(frozen=True)
class ExchangeIntentInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False
