from hashlib import sha256

from ..contracts import Rejected, encode
from .contracts import CONFIRMED, CORRECTED, VOIDED


def single_use_correction_allowed(license_rules):
    value = license_rules.get('correction_allow_single_use', True)
    if type(value) is not bool:
        raise Rejected('invalid-correction-rules', 'correction_allow_single_use must be boolean')
    return value


def validate_correction_rules(license_rules):
    if 'correction_allow_single_use' in license_rules:
        single_use_correction_allowed(license_rules)


def trace_retired_batches(receipts, retired_batches):
    traced = 0
    for entry in receipts.values():
        used = set()
        for item in entry['result'].get('items') or ():
            context = item.get('license_context') or {}
            for observation in context.get('source_observations') or ():
                if isinstance(observation, dict) and isinstance(observation.get('batch'), str):
                    used.add(observation['batch'])
        impacted = sorted(used & retired_batches)
        if impacted and impacted != entry.get('affected_batches'):
            entry['affected_batches'] = impacted
            traced += 1
    return traced


def citation_hold_reason(record, citation, license_as_of, retired_batches):
    if record is None:
        return 'clause-removed'
    start, stop = citation['span']
    if not isinstance(record.get('text'), str) or record['text'][start:stop] != citation['quote']:
        return 'clause-text-changed'
    if record.get('licence_state') != 'open':
        return 'clause-not-open'
    live_from, live_until = record.get('image_license_term_live_from'), record.get('image_license_term_live_until')
    if not all(type(value) is int for value in (live_from, live_until)) or not live_from <= license_as_of < live_until:
        return 'clause-outside-window'
    if record.get('signed') is not True:
        return 'clause-unsigned'
    if (record.get('agreement'), record.get('permitted_use'), record.get('territory')) != (
            citation['agreement'], citation['usage'], citation['territory']):
        return 'clause-scope-changed'
    recorded, renewal_from, renewal_until = record.get('recorded_at'), record.get('renewal_from'), record.get('renewal_until')
    if not all(type(value) is int for value in (recorded, renewal_from, renewal_until)):
        return 'renewal-period-inactive'
    if not recorded <= license_as_of or not renewal_from <= license_as_of < renewal_until:
        return 'renewal-period-inactive'
    if record.get('plan_renewal_batch') in retired_batches:
        return 'batch-withdrawn'
    return None


def restored_entry(record, citation):
    return {'license_section': citation['id'], 'row_version': record['_revision'], 'agreement': citation['agreement'],
            'usage': citation['usage'], 'territory': citation['territory'], 'renewal_until': record['renewal_until'],
            'span': list(citation['span']), 'quote': citation['quote']}


def build_correction(review_form, original_entry, license_edition, retired_batches):
    original = original_entry['result']
    citations = original.get('citations') or ()
    records = {image_license_term['id']: image_license_term for image_license_term in license_edition.image_license_term_records}
    restored, withdrawn = [], []
    for citation in citations:
        record = records.get(citation['id'])
        reason = citation_hold_reason(record, citation, review_form.license_as_of, retired_batches)
        if reason is None:
            restored.append((citation, record))
        else:
            withdrawn.append((citation, reason))
    original_usages = {citation['usage'] for citation in citations}
    promised = original.get('review_before')
    if restored:
        earliest = min(record['renewal_until'] for _, record in restored)
        review_before = earliest if promised is None else min(promised, earliest)
    else:
        review_before = None
    standalone = None
    if not citations:
        state, usable = CONFIRMED, True
    elif not withdrawn and review_before == promised:
        state, usable = CONFIRMED, True
    elif not restored:
        state, usable = VOIDED, False
    elif len({citation['usage'] for citation, _ in restored}) == 1 and len(original_usages) > 1:
        standalone = single_use_correction_allowed(license_edition.license_rules)
        state, usable = (CORRECTED, False) if standalone else (VOIDED, False)
        if not standalone:
            withdrawn.extend((citation, 'standalone-use-denied') for citation, _ in restored)
            restored = []
            review_before = None
    else:
        state, usable = CORRECTED, False
    correction = {'state': state, 'review_id': review_form.review_id, 'request_id': review_form.request_id,
                  'release': license_edition.license_edition_id, 'live_release': license_edition.license_head_version,
                  'at': review_form.license_as_of, 'answer_release': original_entry['against'], 'answer_at': original.get('at'),
                  'agreement': original.get('agreement'), 'original_answer_usable': usable,
                  'restored_uses': sorted({citation['usage'] for citation, _ in restored}),
                  'withdrawn_uses': sorted({citation['usage'] for citation, _ in withdrawn}),
                  'restored': [restored_entry(record, citation) for citation, record in restored],
                  'withdrawn': [{'license_section': citation['id'], 'usage': citation['usage'], 'reason': reason}
                                for citation, reason in withdrawn],
                  'review_before': review_before, 'promised_review_before': promised,
                  'affected_batches': sorted(set(original_entry.get('affected_batches', ())))}
    if standalone is not None:
        correction['standalone_issuable'] = standalone
    correction['receipt'] = sha256(encode(correction).encode()).hexdigest()[:24]
    return correction
