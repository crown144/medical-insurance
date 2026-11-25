# Generated manually for the RuleFlow demo feedback queue.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('results', '0002_result_discharge_date'),
        ('rules', '0006_add_entecavir_compile_example'),
    ]

    operations = [
        migrations.CreateModel(
            name='RuleExecutionFeedback',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('hospitalization_id', models.CharField(db_index=True, max_length=100)),
                ('reviewer_decision', models.CharField(choices=[('compliant', 'Case is compliant'), ('violation', 'Case is a violation'), ('needs_review', 'Needs review')], max_length=32)),
                ('feedback_type', models.CharField(default='other', max_length=64)),
                ('note', models.TextField(blank=True, default='')),
                ('status', models.CharField(choices=[('new', 'New'), ('in_progress', 'In Progress'), ('resolved', 'Resolved')], default='new', max_length=32)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('result', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='feedback_items', to='results.result')),
                ('rule', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='execution_feedback_items', to='rules.rule')),
            ],
            options={
                'verbose_name': '规则执行反馈',
                'verbose_name_plural': '规则执行反馈',
                'ordering': ['-created_at'],
            },
        ),
    ]
