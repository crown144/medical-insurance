from django.test import TestCase
from rest_framework.test import APIRequestFactory

from feijian.models import (
    FeiJianImportBatch,
    FeiJianManualReviewRequest,
    FeiJianRawRecord,
)
from feijian.views import FeiJianImportBatchViewSet


class ReviewRequestTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.batch = FeiJianImportBatch.objects.create(file_name='history.xlsx')
        self.record = FeiJianRawRecord.objects.create(
            import_batch=self.batch,
            row_index=1,
            hospitalization_no='CASE-1',
            issue_description='Historical violation',
        )
        self.view = FeiJianImportBatchViewSet.as_view({
            'post': 'create_review_request',
        })

    def submit(self, request_type, note='Evidence supports this decision.'):
        request = self.factory.post('/review-requests/', {
            'raw_record_id': self.record.id,
            'comparison_status': 'disagreement',
            'request_type': request_type,
            'note': note,
        }, format='json')
        return self.view(request, pk=self.batch.id)

    def test_violation_appeal_is_saved_with_an_auditable_label(self):
        response = self.submit('violation_appeal')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['requestType'], 'violation_appeal')
        review = FeiJianManualReviewRequest.objects.get()
        self.assertTrue(review.note.startswith('[Violation Appeal]'))

    def test_system_feedback_is_saved_with_an_auditable_label(self):
        response = self.submit('system_feedback', 'The rule missed diagnosis evidence.')

        self.assertEqual(response.status_code, 201)
        review = FeiJianManualReviewRequest.objects.get()
        self.assertEqual(review.note, '[System Feedback] The rule missed diagnosis evidence.')

    def test_new_review_actions_require_a_note(self):
        response = self.submit('system_feedback', '')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(FeiJianManualReviewRequest.objects.count(), 0)
