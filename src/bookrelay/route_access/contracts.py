from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole


@dataclass(frozen=True)
class RouteAccessGate:
    selector: str
    subject: str
    kind: str
    pickup_after: int
    arrives_before: int
    reason: str

    @classmethod
    def read(cls, raw):
        community_register_row = as_object(raw, 'restriction')
        selector = community_register_row.get('selector')
        kind = community_register_row.get('kind')
        if selector not in ('identifier', 'source', 'district', 'category', 'audience'):
            raise Problem('unknown_selector', 'restriction selector is not recognized')
        if (kind not in ('suspend', 'allow') or (selector == 'audience') != (kind == 'allow')):
            raise Problem('unknown_rule', 'allow rules require audience and suspension requires a catalog selector')
        opens = whole(community_register_row.get('opens'), 'opens')
        closes = whole(community_register_row.get('closes'), 'closes')
        if opens >= closes:
            raise Problem('invalid_window', 'restriction must have a positive interval')
        return cls(selector, key(community_register_row.get('subject'), 'subject'), kind, opens, closes,
                   key(community_register_row.get('reason'), 'reason'))


@dataclass(frozen=True)
class RouteAccessDemand:
    neighborhood: str | None
    leg_type: str | None
    amount: int
    maximum_bags: float | None
    actor: str

    @classmethod
    def read(cls, raw, volunteer):
        district = key(raw['district'], 'district') if 'district' in raw else None
        category = key(raw['category'], 'category') if 'category' in raw else None
        amount = whole(raw.get('amount', 1), 'amount', 1, 100_000)
        measure = number(raw['bag_count'], 'bag_count') if 'bag_count' in raw else None
        return cls(district, category, amount, measure, volunteer)


@dataclass(frozen=True)
class RouteAccessReview:
    accepted: tuple
    reasons: dict[str, int]
    edition: dict
