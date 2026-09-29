"""O COMBO PRÉ-VIAGEM SAI DE "MEUS DOCUMENTOS".

Pedido do Fred (28/09/2026): *"não quero que o combo gere um arquivo aqui nos
meus documentos; não são meus documentos e não precisa ficar ocupando a minha
memória — esses documentos são da empresa"*.

Os combos montados até aqui nasceram no Drive PESSOAL de quem clicou. Esta
migração os muda de espaço, pasta e arquivos juntos: mudar só a pasta faria a
listagem da empresa mostrá-la vazia, porque ela filtra pelo espaço de cada item.

Ela mexe SÓ nas pastas cujo nome é o do combo, na raiz. Nada mais do Drive de
ninguém muda de lugar — e, como os arquivos continuam com o mesmo dono, nenhum
link que já foi mandado ao guia deixa de abrir.
"""
from django.db import migrations

PREFIXO = 'Combo pré-viagem — '


def para_a_empresa(apps, schema_editor):
    DriveNode = apps.get_model('drive', 'DriveNode')
    pastas = DriveNode.objects.filter(kind='folder', parent__isnull=True,
                                      name__startswith=PREFIXO).exclude(scope='empresa')
    ids = list(pastas.values_list('id', flat=True))
    if not ids:
        return
    DriveNode.objects.filter(id__in=ids).update(scope='empresa')
    DriveNode.objects.filter(parent_id__in=ids).exclude(scope='empresa').update(scope='empresa')


def de_volta(apps, schema_editor):
    """Volta para o Drive pessoal de quem é dono — é de onde vieram."""
    DriveNode = apps.get_model('drive', 'DriveNode')
    pastas = DriveNode.objects.filter(kind='folder', parent__isnull=True,
                                      name__startswith=PREFIXO, scope='empresa')
    ids = list(pastas.values_list('id', flat=True))
    if not ids:
        return
    DriveNode.objects.filter(id__in=ids).update(scope='pessoal')
    DriveNode.objects.filter(parent_id__in=ids).update(scope='pessoal')


class Migration(migrations.Migration):
    dependencies = [('drive', '0013_combos_antigos_ganham_a_porta')]
    operations = [migrations.RunPython(para_a_empresa, de_volta)]
