from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tasks', '0008_task_rule_issues')]

    operations = [
        migrations.AddField(
            model_name='taskrule',
            name='feedback_code',
            field=models.TextField('当前任务确认的规则代码', null=True, blank=True),
        ),
    ]
