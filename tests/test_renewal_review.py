from http.client import HTTPConnection
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json

from tests.fixtures_local import CatalogCase
from image_licensing.contracts import ImageLicenseTermReader, Rejected
from image_licensing.server import Credentials, make_server


class TestReviewRecheck(CatalogCase):

    def issue(self, request_id='renewal-answer', **changes):
        return self.perform(request_id=request_id, **changes)

    def review(self, request_id='renewal-answer', review_id='recheck-1', at=None, reader=None):
        body = {'review_id': review_id, 'request_id': request_id, 'at': self.license_as_of + 100 if at is None else at}
        return self.portal.review(body, self.reader if reader is None else reader)

    def retire_batches(self, *batches, base=1, operation_id='retire-batch', **extra):
        return self.portal.license_registry.publish(
            {'base': base, 'operation_id': operation_id, 'retire_batches': list(batches)} | extra)

    def reviews_held(self):
        with self.portal.license_registry.document.locked() as book:
            return dict(book['reviews'])

    def test_valid_answer_is_confirmed(self):
        self.issue()
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-confirmed')
        self.assertTrue(correction['original_answer_usable'])
        self.assertEqual(correction['restored_uses'], ['credit', 'duration', 'territory'])
        self.assertEqual(correction['withdrawn_uses'], [])
        self.assertEqual(correction['review_before'], correction['promised_review_before'])
        self.assertNotIn('standalone_issuable', correction)

    def test_late_batch_withdrawal_traces_older_answers(self):
        self.issue()
        published = self.retire_batches('readings-1')
        self.assertEqual(published['batches_retired'], 1)
        self.assertEqual(published['replies_traced'], 1)
        correction = self.review()
        self.assertEqual(correction['affected_batches'], ['readings-1'])

    def test_correction_restores_only_the_use_still_proven(self):
        issued = self.issue()
        self.assertEqual(issued['state'], 'license-cited')
        self.retire_batches('readings-1')
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-corrected')
        self.assertEqual(correction['restored_uses'], ['territory'])
        self.assertEqual(correction['withdrawn_uses'], ['credit', 'duration'])
        self.assertEqual({entry['reason'] for entry in correction['withdrawn']}, {'batch-withdrawn'})
        self.assertTrue(correction['standalone_issuable'])
        self.assertFalse(correction['original_answer_usable'])
        self.assertEqual(correction['review_before'], correction['promised_review_before'])

    def test_single_remaining_use_can_be_denied_by_policy(self):
        self.issue()
        self.retire_batches('readings-1', settings={'correction_allow_single_use': False})
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-voided')
        self.assertFalse(correction['standalone_issuable'])
        self.assertFalse(correction['original_answer_usable'])
        self.assertEqual(correction['restored_uses'], [])
        self.assertIn('standalone-use-denied', {entry['reason'] for entry in correction['withdrawn']})

    def test_all_batches_withdrawn_voids_the_answer(self):
        self.issue()
        self.retire_batches('readings-1', 'readings-2')
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-voided')
        self.assertEqual(correction['restored_uses'], [])
        self.assertEqual(correction['withdrawn_uses'], ['credit', 'duration', 'territory'])
        self.assertNotIn('standalone_issuable', correction)
        self.assertIsNone(correction['review_before'])

    def test_withdrawn_batch_stays_basisless_after_rollback(self):
        self.issue()
        self.retire_batches('readings-1')
        before = self.review(review_id='recheck-before-rollback')
        self.portal.license_registry.rollback({'base': 2, 'to': 1, 'operation_id': 'restore-catalog'})
        after = self.review(review_id='recheck-after-rollback')
        self.assertEqual(after['state'], before['state'])
        self.assertEqual(after['restored_uses'], before['restored_uses'])
        self.assertEqual({entry['reason'] for entry in after['withdrawn']}, {'batch-withdrawn'})

    def test_review_retry_across_versions_adds_no_new_receipt(self):
        self.issue()
        self.retire_batches('readings-1')
        first = self.review()
        self.amend_license(2, license_rules={'review_note': 'catalog moved on'})
        again = self.review()
        self.assertEqual(first, again)
        self.assertEqual(first['release'], again['release'])
        self.assertEqual(len(self.reviews_held()), 1)

    def test_same_review_identifier_cannot_describe_another_form(self):
        self.issue()
        self.review()
        with self.assertRaises(Rejected) as conflict:
            self.review(at=self.license_as_of + 200)
        self.assertEqual(conflict.exception.code, 'review-id-in-use')
        self.assertEqual(conflict.exception.status, 409)

    def test_unknown_reply_is_reported(self):
        with self.assertRaises(Rejected) as conflict:
            self.review(request_id='never-issued')
        self.assertEqual(conflict.exception.code, 'unknown-reply')
        self.assertEqual(conflict.exception.status, 404)

    def test_other_readers_cannot_review_an_answer(self):
        self.issue()
        outsider = ImageLicenseTermReader('someone-else', ('public',))
        with self.assertRaises(Rejected) as conflict:
            self.review(reader=outsider)
        self.assertEqual(conflict.exception.code, 'unknown-reply')

    def test_new_answers_stop_using_withdrawn_batch_evidence(self):
        self.retire_batches('readings-1')
        issued = self.issue(request_id='after-withdrawal')
        contexts = {item['license_section']: item.get('license_context') for item in issued['items']}
        self.assertIsNone(contexts['repro-2024'])
        self.assertIsNone(contexts['repro-credit'])
        self.assertEqual(contexts['repro-territory']['source_observations'][0]['batch'], 'readings-2')

    def test_correction_never_extends_the_promised_deadline(self):
        issued = self.issue()
        territory = self.sample['initial']['upsert'][2]
        self.amend_license(upsert=[territory | {'renewal_until': issued['review_before'] + 5000}])
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-confirmed')
        self.assertEqual(correction['review_before'], issued['review_before'])

    def test_earlier_clause_deadline_shortens_the_correction(self):
        issued = self.issue()
        territory = self.sample['initial']['upsert'][2]
        self.amend_license(upsert=[territory | {'renewal_until': issued['review_before'] - 500}])
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-corrected')
        self.assertLess(correction['review_before'], correction['promised_review_before'])
        self.assertFalse(correction['original_answer_usable'])

    def test_removed_clause_cannot_support_a_use(self):
        self.issue()
        self.amend_license(remove=['repro-territory', 'repro-credit'])
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-corrected')
        self.assertEqual(correction['restored_uses'], ['duration'])
        self.assertEqual({entry['reason'] for entry in correction['withdrawn']}, {'clause-removed'})

    def test_fallback_answer_has_no_clause_to_withdraw(self):
        self.portal.license_registry.publish(self.sample['incident'])
        degraded = self.issue()
        self.assertEqual(degraded['state'], 'ask-rights-team')
        correction = self.review()
        self.assertEqual(correction['state'], 'answer-confirmed')
        self.assertTrue(correction['original_answer_usable'])
        self.assertEqual(correction['restored_uses'], [])


class TestReviewEndpoint(CatalogCase):
    def setUp(self):
        super().setUp()
        authority = Credentials('runtime-proof-key', ())
        self.http = make_server(self.portal, credentials=authority)
        thread = Thread(target=self.http.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.origin = f'http://127.0.0.1:{self.http.server_port}'

    def call(self, path, data=None, credential=None):
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        if credential:
            headers['Authorization'] = 'Bearer ' + credential
        license_payload = None if data is None else json.dumps(data).encode()
        request = Request(self.origin + path, data=license_payload, headers=headers)
        try:
            license_result = urlopen(request, timeout=3)
        except HTTPError as error:
            license_result = error
        with license_result:
            return license_result.status, json.load(license_result)

    def test_review_roundtrip_over_http(self):
        status, inventory = self.call('/routes')
        self.assertIn('/api/rights/review', inventory['routes']['POST'])
        self.call('/api/rights/answer', self.license_request_body(request_id='renewal-answer'))
        withdrawal = {'base': 1, 'operation_id': 'retire-readings-1', 'retire_batches': ['readings-1']}
        self.assertEqual(200, self.call('/api/releases', withdrawal, 'runtime-proof-key')[0])
        form = {'review_id': 'recheck-http', 'request_id': 'renewal-answer', 'at': self.license_as_of + 100}
        status, correction = self.call('/api/rights/review', form)
        self.assertEqual(status, 200)
        self.assertEqual(correction['state'], 'answer-corrected')
        self.assertEqual(correction['restored_uses'], ['territory'])
        status, replay = self.call('/api/rights/review', form)
        self.assertEqual((status, replay), (200, correction))

    def test_review_of_missing_answer_is_structured(self):
        form = {'review_id': 'recheck-none', 'request_id': 'never-issued', 'at': self.license_as_of}
        status, denied = self.call('/api/rights/review', form)
        self.assertEqual((status, denied['error']), (404, 'unknown-reply'))
