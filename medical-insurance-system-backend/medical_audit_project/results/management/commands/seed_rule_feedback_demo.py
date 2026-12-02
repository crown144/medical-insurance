from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from results.models import Result, RuleExecutionFeedback


DEMO_FEEDBACK = (
    {
        'rule_id': 'imp_54_3',
        'hospitalization_id': 'ZY00002314',
        'reviewer_decision': 'needs_review',
        'feedback_type': 'policy_compilation',
        'note': (
            'The record documents prior lamivudine prophylaxis. Please confirm whether '
            'prophylactic exposure should count as nucleos(t)ide-experienced treatment.'
        ),
        'status': 'in_progress',
        'age': timedelta(days=2, hours=3),
    },
    {
        'rule_id': 'imp_69_1',
        'hospitalization_id': 'ZY00000724',
        'reviewer_decision': 'compliant',
        'feedback_type': 'evidence_missed',
        'note': (
            'The progress note documents reflux esophagitis and prior omeprazole use. '
            'The assessment appears to have checked only the structured diagnosis list.'
        ),
        'status': 'new',
        'age': timedelta(hours=4),
    },
    {
        'rule_id': 'imp_54_2',
        'hospitalization_id': 'ZY00000724',
        'reviewer_decision': 'violation',
        'feedback_type': 'assessment_confirmed',
        'note': (
            'No hyperphosphatemia diagnosis, synonym, or supporting ICD-10 code was '
            'found. The restricted-use violation is confirmed.'
        ),
        'status': 'resolved',
        'age': timedelta(days=5, hours=2),
    },
    {
        'rule_id': 'imp_58_5',
        'hospitalization_id': 'ZY00002315',
        'reviewer_decision': 'needs_review',
        'feedback_type': 'policy_compilation',
        'note': (
            'The two HbA1c tests belong to separate encounters. Please confirm whether '
            'the 15-day frequency window should cross encounter boundaries.'
        ),
        'status': 'new',
        'age': timedelta(days=1, hours=1),
    },
    {
        'rule_id': 'imp_54_5',
        'hospitalization_id': 'ZY00002315',
        'reviewer_decision': 'compliant',
        'feedback_type': 'evidence_interpreted_incorrectly',
        'note': (
            'The additional charge is recorded as a separately billable reagent rather '
            'than an increased HbA1c unit price. Please review the price-field binding.'
        ),
        'status': 'in_progress',
        'age': timedelta(days=3, hours=5),
    },
)


class Command(BaseCommand):
    help = 'Create or refresh five Rule Feedback records for the RuleFlow demo.'

    @transaction.atomic
    def handle(self, *args, **options):
        now = timezone.now()
        touched_ids = []

        for spec in DEMO_FEEDBACK:
            existing = RuleExecutionFeedback.objects.filter(
                rule__rule_id=spec['rule_id'],
                hospitalization_id=spec['hospitalization_id'],
            ).select_related('result').first()
            result = existing.result if existing else Result.objects.filter(
                rule__rule_id=spec['rule_id'],
                hospitalization_id=spec['hospitalization_id'],
            ).select_related('rule').order_by('-id').first()
            if result is None:
                raise CommandError(
                    'Missing audit result for '
                    f"{spec['rule_id']} / {spec['hospitalization_id']}."
                )

            feedback = existing or RuleExecutionFeedback(result=result)
            feedback.rule = result.rule
            feedback.hospitalization_id = result.hospitalization_id
            feedback.reviewer_decision = spec['reviewer_decision']
            feedback.feedback_type = spec['feedback_type']
            feedback.note = spec['note']
            feedback.status = spec['status']
            feedback.save()
            RuleExecutionFeedback.objects.filter(pk=feedback.pk).update(
                created_at=now - spec['age'],
            )
            touched_ids.append(feedback.pk)

        self.stdout.write(self.style.SUCCESS(
            f"Rule Feedback demo data is ready: {len(touched_ids)} records "
            f"(IDs: {', '.join(map(str, touched_ids))})."
        ))
