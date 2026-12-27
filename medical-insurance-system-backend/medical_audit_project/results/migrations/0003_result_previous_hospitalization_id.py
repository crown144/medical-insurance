from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('results', '0002_result_discharge_date')]

    operations = [
        migrations.AddField(
            model_name='result',
            name='previous_hospitalization_id',
            field=models.CharField('前次住院流水号', max_length=100, null=True, blank=True),
        ),
    ]
