from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tasks', '0006_task_self_reflection')]

    operations = [
        migrations.AlterField(
            model_name='task',
            name='mdc_org_cd',
            field=models.CharField(blank=True, default='', max_length=64, verbose_name='医疗机构代码'),
        ),
        migrations.AddField(
            model_name='task',
            name='data_source',
            field=models.CharField(
                choices=[('legacy', '原有医疗数据源'), ('hainan_emr', '海南三医电子病历')],
                default='legacy',
                max_length=20,
                verbose_name='病历数据源',
            ),
        ),
        migrations.AddField(
            model_name='task',
            name='dss_nm',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='病种名称'),
        ),
    ]
