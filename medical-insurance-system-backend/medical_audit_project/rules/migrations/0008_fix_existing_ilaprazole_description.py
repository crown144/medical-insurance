from django.db import migrations


DESCRIPTION_ZH = '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药。'
DESCRIPTION_EN = (
    'Limited to second-line treatment for patients diagnosed with '
    'duodenal ulcer or reflux esophagitis.'
)
LEGACY_DESCRIPTION = '限有十二指肠溃疡、反流性食管炎诊断患者'


def fix_existing_ilaprazole_description(apps, schema_editor):
    Rule = apps.get_model('rules', 'Rule')
    ExtractedRule = apps.get_model('rule_import', 'ExtractedRule')

    Rule.objects.filter(
        drug_name__in=['艾普拉唑', 'Ilaprazole'],
        description__in=[LEGACY_DESCRIPTION, f'{LEGACY_DESCRIPTION}。'],
    ).update(description=DESCRIPTION_ZH)

    extracted_rules = ExtractedRule.objects.filter(
        constrained_object__in=['艾普拉唑', 'Ilaprazole'],
        constraint_value__in=[LEGACY_DESCRIPTION, f'{LEGACY_DESCRIPTION}。'],
    )
    for extracted in extracted_rules:
        source = dict(extracted.source or {})
        source['constrained_object_en'] = 'Ilaprazole'
        source['constraint_value_en'] = DESCRIPTION_EN
        extracted.constraint_value = DESCRIPTION_ZH
        extracted.source = source
        extracted.save(update_fields=['constraint_value', 'source'])


class Migration(migrations.Migration):
    dependencies = [
        ('rules', '0007_update_ilaprazole_second_line_description'),
        ('rule_import', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            fix_existing_ilaprazole_description,
            migrations.RunPython.noop,
        ),
    ]
