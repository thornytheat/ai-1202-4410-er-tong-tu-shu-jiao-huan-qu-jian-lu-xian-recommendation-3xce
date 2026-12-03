import json

from ..storage import Problem, encoded, fingerprint
from ..pass_review.contracts import ROUTE_CONFIRM_KINDS
from ..pass_review.service import PassCorrectionService
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import PickupPassAction


class PickupPassReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, handoff_order):
        # An omitted time stays absent from the retry signature.
        return fingerprint(handoff_order)

    def cached(self, community_register_transaction, volunteer, request_id, digest, editions):
        community_register_previous = community_register_transaction.receipt(volunteer, request_id)
        if community_register_previous is None:
            return None
        token, pickup_result = community_register_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(pickup_result, editions)

    def retrieve(self, community_register_transaction, volunteer, request_id, editions):
        stored = community_register_transaction.receipt(volunteer, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def read(self, community_register_transaction, volunteer, request_id):
        """Subject-scoped raw read that never applies edition invalidation.

        更正裁决针对旧单冻结快照，因此走这条只读通道；版本变更仍由
        :meth:`retrieve` 的 ``edition_changed`` 处理普通换版回读。
        """
        stored = community_register_transaction.receipt(volunteer, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return stored[1]

    def write(self, community_register_transaction, volunteer, handoff_order, digest, handoff_order_terms, relay_hits, exchange_review, route_pass, binding):
        pickup_result = assemble(handoff_order, handoff_order_terms, relay_hits, exchange_review, route_pass, binding, outcome_view)
        community_register_transaction.save_receipt(volunteer, handoff_order['request_id'], digest, pickup_result)
        return json.loads(encoded(pickup_result))

    def recheck(self, community_register_transaction, pickup_result, volunteer, now, community_register, exchange_constraints):
        saved = {line['identifier'] for line in pickup_result['pickup_routes']}
        if not saved:
            return pickup_result
        generation = pickup_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = community_register.at(community_register_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = community_register.at(community_register_transaction, pickup_result['as_of'])[1]
        targets = tuple(relay for relay in current_entries if relay.leg_reference in saved)
        bag_limit_permitted = exchange_constraints.covers(community_register_transaction, volunteer, targets, now)
        if saved != bag_limit_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return pickup_result

    def history(self, community_register_transaction, volunteer, subject, at):
        return occurrences(community_register_transaction, volunteer, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, community_register_transaction, volunteer, raw, time, editions, recheck):
        action = PickupPassAction.read(raw)
        confirm_kinds = set(self.settings.get('route_confirm_actions', ROUTE_CONFIRM_KINDS))
        if self.settings['shared_history'] and volunteer not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions'] and action.kind not in confirm_kinds:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        community_register_previous = community_register_transaction.action(volunteer, action.action_id)
        if community_register_previous is not None:
            if json.loads(community_register_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': community_register_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(community_register_transaction, volunteer, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        if action.kind in confirm_kinds:
            # 确认路线与回读共用更正裁决结论：被判停用的凭单不能确认照走。
            review = PassCorrectionService(self.settings).review(
                community_register_transaction, answer, time, volunteer)
            if review['status'] == 'suspend':
                raise Problem('pass_suspended', review['message'], 409)
            bag_limit_target = ''
            route_extra = {'verdict': review['status'], 'correction_ids': review['correction_ids']}
        else:
            bag_limit_target = event_target(answer, action.item_id, action.kind)
            route_extra = {}
        routing = answer['details'].get('routing', {})
        community_register_transaction.save_action(volunteer, action.action_id, action.request_id, bag_limit_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name'), **route_extra})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}
