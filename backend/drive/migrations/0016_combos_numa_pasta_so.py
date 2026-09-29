"""OS COMBOS QUE JÁ EXISTEM VÃO PARA DENTRO DE UMA PASTA SÓ.

Pedido do Fred (29/09/2026): *"ele vai gerar uma pasta pra cada voucher; faz uma
pasta e bota todas as subpastas dentro dela"*. Cada viagem vira uma pasta, e num
ano são dezenas delas soltas na raiz dos Documentos da empresa — misturadas com
o que não tem nada a ver com combo.

Mover não mexe em link nenhum: o endereço público aponta para a PASTA, não para
o caminho dela. Quem já recebeu o combo continua abrindo o mesmo endereço.

A pasta-mãe nasce com o dono do primeiro combo encontrado — alguém precisa ser
o dono, e é quem já respondia pelos arquivos que estão indo para dentro dela.
"""
from django.db import migrations

PREFIXO = 'Combo pré-viagem — '
NOME_DA_MAE = 'Combos pré-viagem'


def juntar(apps, schema_editor):
    DriveNode = apps.get_model('drive', 'DriveNode')
    soltas = list(DriveNode.objects.filter(kind='folder', parent__isnull=True,
                                           name__startswith=PREFIXO, is_deleted=False)
                  .exclude(name=NOME_DA_MAE))
    if not soltas:
        return
    mae = DriveNode.objects.filter(kind='folder', parent__isnull=True, scope='empresa',
                                   name=NOME_DA_MAE, is_deleted=False).first()
    if mae is None:
        mae = DriveNode.objects.create(owner_id=soltas[0].owner_id, kind='folder',
                                       name=NOME_DA_MAE, scope='empresa')
    DriveNode.objects.filter(id__in=[p.id for p in soltas]).update(parent=mae, scope='empresa')


def desfazer(apps, schema_editor):
    """Devolve as pastas para a raiz e some com a mãe (se ficar vazia)."""
    DriveNode = apps.get_model('drive', 'DriveNode')
    mae = DriveNode.objects.filter(kind='folder', parent__isnull=True,
                                   name=NOME_DA_MAE).first()
    if mae is None:
        return
    DriveNode.objects.filter(parent=mae, name__startswith=PREFIXO).update(parent=None)
    if not DriveNode.objects.filter(parent=mae).exists():
        mae.delete()


class Migration(migrations.Migration):
    dependencies = [('drive', '0015_senha_do_link_pode_ser_lida')]
    operations = [migrations.RunPython(juntar, desfazer)]
