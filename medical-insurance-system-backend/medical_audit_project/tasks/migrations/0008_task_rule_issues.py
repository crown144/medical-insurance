from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tasks', '0007_task_hainan_emr_source')]

    operations = [
        migrations.AddField(
            model_name='task',
            name='rule_issues',
            field=models.JSONField('未完成的规则审核', blank=True, null=True, default=list),
        ),
    ]
