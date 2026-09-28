from django.db import migrations

# OS COMBOS QUE JÁ ESTÃO NA RUA TAMBÉM GANHAM A PORTA.
#
# A porta nova (CPF e data de nascimento do guia) passa a valer para todo combo
# gerado daqui em diante. Mas os links já mandados continuariam abrindo para
# quem tivesse o endereço — e são justamente os que já estão circulando por
# e-mail e WhatsApp há mais tempo. Deixar só os novos protegidos seria proteger
# o que ainda não vazou e não o que já pode ter vazado.
#
# O vínculo é descoberto pelo nome da pasta, que o botão do combo monta sempre
# no mesmo formato ("Combo pré-viagem — NOME DA LISTA"). Quando o nome não
# casa com nenhuma lista — porque alguém renomeou a pasta, ou a lista — o link
# fica como está: é melhor um link antigo sem a porta nova do que trancar o
# material da viagem errada.
#
# NUNCA ESTOURA (ver `migracao-nao-derruba-servidor`): o `migrate` roda com
# `set -e` no entrypoint, e uma exceção aqui mataria o container. O que não der
# certo fica anotado no log e o deploy segue.

PREFIXO = 'Combo pré-viagem — '


def amarrar(apps, schema_editor):
    import logging
    log = logging.getLogger(__name__)
    Link = apps.get_model('drive', 'DrivePublicLink')
    Lista = apps.get_model('trips', 'PassengerList')
    amarrados, sem_dono = 0, 0
    for link in Link.objects.filter(lista_do_guia__isnull=True, revoked_at__isnull=True,
                                    node__kind='folder', node__name__startswith=PREFIXO
                                    ).select_related('node'):
        try:
            nome = link.node.name[len(PREFIXO):].strip()
            lista = Lista.objects.filter(name=nome, is_deleted=False).order_by('id').first()
            if lista is None:
                sem_dono += 1
                continue
            link.lista_do_guia_id = lista.id
            link.save(update_fields=['lista_do_guia'])
            amarrados += 1
        except Exception as erro:                                   # noqa: BLE001
            log.warning('combo antigo %s não ganhou a porta: %s', link.pk, erro)
    if amarrados or sem_dono:
        log.info('porta do guia: %s combo(s) amarrados, %s sem lista correspondente',
                 amarrados, sem_dono)


def soltar(apps, schema_editor):
    """Voltar atrás tira a porta dos links que esta migração amarrou.

    Não dá para distinguir aqui os que ela amarrou dos que nasceram amarrados
    depois — e é por isso que ela desfaz TODOS: voltar uma migração é voltar ao
    mundo em que a coluna não existia.
    """
    Link = apps.get_model('drive', 'DrivePublicLink')
    Link.objects.filter(lista_do_guia__isnull=False).update(lista_do_guia=None)


class Migration(migrations.Migration):

    dependencies = [
        ('drive', '0012_porta_do_guia_no_link'),
        ('trips', '0053_padrao_no_banco'),
    ]

    operations = [
        migrations.RunPython(amarrar, soltar),
    ]
