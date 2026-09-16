"""A ESTRELINHA nos dados bancários: a primeira chave PIX e a primeira conta de
cada agência (que eram "a principal" pela posição) ficam marcadas como preferidas."""
from django.db import migrations


def marcar_a_primeira(apps, schema_editor):
    Agency = apps.get_model('agencies', 'Agency')
    for a in Agency.objects.only('id', 'pix_keys', 'bank_accounts'):
        mudou = []
        for campo in ('pix_keys', 'bank_accounts'):
            itens = getattr(a, campo) or []
            if itens and not any(isinstance(x, dict) and x.get('preferred') for x in itens):
                for n, x in enumerate(itens):
                    if isinstance(x, dict):
                        x['preferred'] = n == 0
                mudou.append(campo)
        if mudou:
            a.save(update_fields=mudou)


class Migration(migrations.Migration):
    dependencies = [('agencies', '0021_dados_bancarios')]
    operations = [migrations.RunPython(marcar_a_primeira, migrations.RunPython.noop)]
