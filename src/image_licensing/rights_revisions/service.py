from ..contracts import Rejected, identifier, integer, object_value
from ..renewal_review.service import trace_retired_batches
from .contracts import ImageLicenseTermAmendment, license_fingerprint
from .index_storage import CatalogFile, lookup_license_release, read_license_release


def replay(book, name, digest):
    license_match = book['amendments'].get(name)
    if license_match is None:
        return None
    if license_match['digest'] != digest:
        raise Rejected('operation-id-in-use', 'This operation identifier describes another change', 409)
    return license_match['result']


def require_current(book, proposed):
    if book['head'] != proposed:
        raise Rejected('stale-base', 'Re-read the current version before submitting an amendment', 409)


def record_license_release(book, license_number, parent, license_operation, digest, chapter, measures):
    book['releases'][str(license_number)] = chapter
    book['head'] = license_number
    license_entry = {'revision': license_number, 'parent': parent, **measures}
    book['amendments'][license_operation] = {'digest': digest, 'result': license_entry}
    return license_entry


class ImageLicenseTermRegister:
    def __init__(self, path, license_tokenizer, *, retire_image_license_term_withdrawals=False, validate=None):
        self.document = CatalogFile(path)
        self.license_term_extractor = license_tokenizer
        self.validate = validate
        self.retire_on_remove = retire_image_license_term_withdrawals

    def current_license(self):
        with self.document.locked() as book:
            return book['head']

    def license_snapshot(self, license_edition_id=None):
        with self.document.locked() as book:
            return read_license_release(book, book['head'] if license_edition_id is None else license_edition_id, self.license_term_extractor)

    def publish(self, license_request_body):
        update = ImageLicenseTermAmendment.from_body(license_request_body)
        signature = license_fingerprint({'append': license_request_body})
        with self.document.locked(amend_license=True) as book:
            saved = replay(book, update.operation_id, signature)
            if saved is not None:
                return saved
            require_current(book, update.license_version)
            next_license_version = book['head'] + 1
            prior_license_entry = lookup_license_release(book, update.license_version)
            rules = {**prior_license_entry['rules'], **update.license_rules}
            if self.validate is not None:
                self.validate(rules)
            forbidden = set(book['retired'])
            if any(license_record['id'] in forbidden for license_record in update.upserts):
                raise Rejected('record-revoked', 'A retired object identifier cannot be reused', 409)
            overlay = {license_record['id']: dict(license_record, _revision=next_license_version) for license_record in update.upserts}
            changed = {**prior_license_entry['records'], **overlay}
            book['latest'].update(overlay)
            for key in update.withdrawals + update.revocations:
                changed.pop(key, None)
            retired = set(update.revocations)
            if self.retire_on_remove:
                retired.update(update.withdrawals)
            book['retired'] = sorted(forbidden | retired)
            retired_batches = set(book.get('retired_batches', ())) | set(update.retired_batches)
            book['retired_batches'] = sorted(retired_batches)
            traced = trace_retired_batches(book['receipts'], retired_batches)
            chapter = {'records': changed, 'rules': rules}
            audit = {'upserted': len(overlay), 'withdrawn': len(update.withdrawals), 'retired': len(retired),
                     'batches_retired': len(book['retired_batches']), 'replies_traced': traced}
            return record_license_release(book, next_license_version, update.license_version, update.operation_id, signature, chapter, audit)

    def rollback(self, license_request_body):
        update = object_value(license_request_body, 'rollback')
        if set(update) != {'to', 'base', 'operation_id'}:
            raise Rejected('invalid-rollback', 'Specify the live and requested revisions and an operation token')
        license_token = identifier(update['operation_id'], 'operation_id')
        expected_license_version = integer(update['base'], 'base')
        destination = integer(update['to'], 'to', 1)
        signature = license_fingerprint({'restore': update})
        with self.document.locked(amend_license=True) as book:
            prior_license_entry = replay(book, license_token, signature)
            if prior_license_entry is not None:
                return prior_license_entry
            require_current(book, expected_license_version)
            if destination >= expected_license_version:
                raise Rejected('invalid-rollback', 'Destination must be an older published version')
            chapter = lookup_license_release(book, destination)
            return record_license_release(book, expected_license_version + 1, destination, license_token, signature, chapter, {'rollback_from': expected_license_version})

    def decide(self, license_renewal_need, license_request_body, evaluate_license):
        license_stamp = license_fingerprint(license_request_body)
        license_principal = license_renewal_need.actor.owner_key
        with self.document.locked(amend_license=True) as book:
            original = book['receipts'].get(license_renewal_need.license_token)
            license_head_version = book['head']
            if not license_head_version:
                raise Rejected('catalog-empty', 'Initial catalog publication required', 503)
            license_chosen = license_head_version if license_renewal_need.license_edition_id is None else license_renewal_need.license_edition_id
            if original:
                if (original['principal'], original['stamp'], original['against']) != (license_principal, license_stamp, license_head_version):
                    raise Rejected('decision-id-in-use', 'This identifier already belongs to a different decision', 409)
                return original['result']
            prior_license_receipt = book['receipts'].get(license_renewal_need.previous) if license_renewal_need.previous else None
            earlier = prior_license_receipt['result'] if prior_license_receipt and prior_license_receipt['principal'] == license_principal else None
            license_response = evaluate_license(read_license_release(book, license_chosen, self.license_term_extractor), None, earlier)
            book['receipts'][license_renewal_need.license_token] = {'principal': license_principal, 'stamp': license_stamp, 'against': license_head_version, 'result': license_response}
            return license_response

    def review(self, review_form, license_request_body, evaluate_review):
        signature = license_fingerprint({'review': license_request_body})
        with self.document.locked(amend_license=True) as book:
            reviews = book.setdefault('reviews', {})
            saved = reviews.get(review_form.review_id)
            if saved is not None:
                if saved['fingerprint'] != signature:
                    raise Rejected('review-id-in-use', 'This identifier already belongs to a different review', 409)
                return saved['result']
            if not book['head']:
                raise Rejected('catalog-empty', 'Initial catalog publication required', 503)
            original = book['receipts'].get(review_form.request_id)
            if original is None:
                raise Rejected('unknown-reply', 'No issued answer is recorded for this identifier', 404)
            license_edition = read_license_release(book, book['head'], self.license_term_extractor)
            license_correction = evaluate_review(review_form, original, license_edition, set(book.get('retired_batches', ())))
            reviews[review_form.review_id] = {'fingerprint': signature, 'request_id': review_form.request_id, 'result': license_correction}
            return license_correction
