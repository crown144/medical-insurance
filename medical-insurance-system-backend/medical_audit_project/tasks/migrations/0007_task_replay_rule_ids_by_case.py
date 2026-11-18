from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tasks', '0006_task_self_reflection')]

    operations = [
        migrations.AddField(
            model_name='task',
            name='replay_rule_ids_by_case',
            field=models.JSONField(blank=True, default=dict, verbose_name='历史回放病例规则范围'),
        ),
    ]
