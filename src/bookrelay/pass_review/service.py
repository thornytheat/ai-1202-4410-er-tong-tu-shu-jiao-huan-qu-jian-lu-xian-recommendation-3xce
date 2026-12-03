import json

from ..relay_stops.changes import visible_entries
from ..storage import Problem, encoded, fingerprint
from ..travel_bridge.service import TravelBridgeObservations
from .contracts import SegmentCorrection, SUSPEND
from .engine import adjudicate


class PassCorrectionService:
    """站点路段读数更正的幂等登记与已签发凭单裁决。"""

    def __init__(self, settings, features=None):
        self.settings = settings
        self.features = features or TravelBridgeObservations(settings)

    # ------------------------------------------------------------------ 更正登记
    def apply(self, transaction, raw, now):
        correction = SegmentCorrection.read(raw, now=now)
        # 幂等身份只认提交文档本身：重试可能发生在另一个进程或另一个秒级时刻，
        # 行内省略的采样/交付时钟会按受理时刻补默认值，绝不能进入去重签名。
        signature = fingerprint(raw)
        previous = transaction.correction(correction.correction_id)
        if previous is not None:
            if previous['signature'] != signature:
                raise Problem('correction_conflict',
                              f'correction {correction.correction_id} was already submitted with different rows', 409)
            stored = json.loads(previous['result'])
            return {**stored, 'duplicate': True, 'recorded_at': previous['happened']}

        accepted_rows = []
        rejected = []
        for line, raw_row in enumerate(correction.raw_rows, 1):
            try:
                accepted_rows.append(SegmentCorrection.read_row(raw_row, correction.effective_at or now))
            except Problem as error:
                rejected.append({'row': line, 'reason': error.code})

        canonical = correction.canonical(accepted_rows)
        visible = sum(1 for row in accepted_rows
                      if row['received'] <= now and row['sampled'] <= now)
        result = {
            'correction_id': correction.correction_id,
            'duplicate': False,
            'effective_at': correction.effective_at,
            'accepted': len(accepted_rows),
            'stored': len(accepted_rows),
            'rejected': rejected,
            'visible_rows': visible,
            'pending_rows': len(accepted_rows) - visible,
            'recorded_at': now,
        }
        transaction.save_correction(correction.correction_id, signature,
                                    encoded(canonical), now, encoded(result))
        impact = self.impact(transaction, now)
        result['impact'] = impact
        return result

    def list_corrections(self, transaction):
        return transaction.corrections()

    # ------------------------------------------------------------------ 凭单裁决
    def _correction_documents(self, transaction):
        return [{'document': json.loads(row['document']), 'happened': row['happened']}
                for row in transaction.corrections()]

    def _features_for_receipt(self, transaction, receipt, leg_ids, now):
        generation = receipt.get('binding', {}).get('query_editions', {}).get('catalog', {}).get('generation')
        if not generation:
            return {}
        edition = transaction.edition('catalog', generation=generation)
        if edition.generation == 0:
            return {}
        entries = visible_entries(edition)
        wanted = [entry for entry in entries if entry.leg_reference in leg_ids]
        if not wanted:
            return {}
        _, feature_map = self.features.at(transaction, wanted, now)
        return feature_map

    def review(self, transaction, receipt, now, principal=None):
        leg_ids = set()
        for route in receipt.get('details', {}).get('allocation_notes', {}).get('handoff_path', {}).values():
            for node in route.values():
                if isinstance(node, dict) and node.get('point'):
                    leg_ids.add(node['point'])
        for line in receipt.get('pickup_routes', ()):
            leg_ids.add(line['identifier'])
        feature_map = self._features_for_receipt(transaction, receipt, leg_ids, now)
        documents = self._correction_documents(transaction)
        return adjudicate(receipt, documents, feature_map, now, self.settings, principal)

    def review_receipt_row(self, transaction, row, now):
        receipt = json.loads(row['result'])
        review = self.review(transaction, receipt, now, row['principal'])
        return {'principal': row['principal'], 'request_id': row['request_id'],
                'subject': receipt.get('subject'), 'trip_review': review}

    def review_all(self, transaction, now, principal=None):
        rows = transaction.receipt_rows(principal)
        return [self.review_receipt_row(transaction, row, now) for row in rows]

    def impact(self, transaction, now):
        reviews = self.review_all(transaction, now)
        suspended = [{'principal': item['principal'], 'request_id': item['request_id'],
                      'reason': item['trip_review']['reason'],
                      'routes': [route['route'] for route in item['trip_review']['routes']
                                 if route['affected'] and not route['revised']['fits']]}
                     for item in reviews if item['trip_review']['status'] == SUSPEND]
        return {'reviewed': len(reviews), 'suspended_count': len(suspended),
                'suspended': suspended,
                'proceed_count': sum(1 for item in reviews if item['trip_review']['status'] != SUSPEND)}
