from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('feijian', '0002_rename_feijian_raw_hospita_idx_feijian_fei_hospita_86791a_idx_and_more')]

    operations = [
        migrations.CreateModel(
            name='FeiJianManualReviewRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('hospitalization_no', models.CharField(max_length=64)),
                ('audit_task_id', models.CharField(blank=True, default='', max_length=64)),
                ('comparison_status', models.CharField(blank=True, default='', max_length=32)),
                ('note', models.TextField(blank=True, default='')),
                ('status', models.CharField(choices=[('under_review', 'Under Review')], default='under_review', max_length=32)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('import_batch', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='manual_review_requests', to='feijian.feijianimportbatch')),
                ('raw_record', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='manual_review_requests', to='feijian.feijianrawrecord')),
            ],
            options={'ordering': ['-created_at']},
        ),
    ]
