from django.db import migrations


DESCRIPTION_ZH = '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药。'
DESCRIPTION_EN = (
    'Limited to second-line treatment for patients diagnosed with '
    'duodenal ulcer or reflux esophagitis.'
)
LEGACY_DESCRIPTIONS = {
    '使用艾普拉唑须有十二指肠溃疡、反流性食管炎诊断',
    '限有十二指肠溃疡、反流性食管炎诊断的患者',
    '限有十二指肠溃疡、反流性食管炎诊断患者',
    'Limited to patients with diagnosis of duodenal ulcer or reflux esophagitis',
    'Limited to patients with a diagnosis of duodenal ulcer or reflux esophagitis',
    'Limited to patients diagnosed with duodenal ulcer or reflux esophagitis',
}


def update_ilaprazole_description(apps, schema_editor):
    Rule = apps.get_model('rules', 'Rule')
    ExtractedRule = apps.get_model('rule_import', 'ExtractedRule')

    for rule in Rule.objects.filter(drug_name__in=['艾普拉唑', 'Ilaprazole']):
        description = (rule.description or '').strip()
        is_legacy = description.rstrip('。.') in LEGACY_DESCRIPTIONS
        is_current = description.rstrip('。') == DESCRIPTION_ZH.rstrip('。')
        if is_legacy or is_current:
            rule.description = DESCRIPTION_ZH
            rule.save(update_fields=['description', 'updated_at'])

    for extracted in ExtractedRule.objects.filter(constrained_object__in=['艾普拉唑', 'Ilaprazole']):
        constraint = (extracted.constraint_value or '').strip()
        is_legacy = constraint.rstrip('。.') in LEGACY_DESCRIPTIONS
        is_current = constraint.rstrip('。') == DESCRIPTION_ZH.rstrip('。')
        if not is_legacy and not is_current:
            continue
        source = dict(extracted.source or {})
        source['constrained_object_en'] = 'Ilaprazole'
        source['constraint_value_en'] = DESCRIPTION_EN
        extracted.constraint_value = DESCRIPTION_ZH
        extracted.source = source
        extracted.save(update_fields=['constraint_value', 'source'])


class Migration(migrations.Migration):
    dependencies = [
        ('rules', '0006_add_entecavir_compile_example'),
        ('rule_import', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            update_ilaprazole_description,
            migrations.RunPython.noop,
        ),
    ]
