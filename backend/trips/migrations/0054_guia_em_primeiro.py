"""O guia vira o número 1 nas listas QUE JÁ EXISTEM.

A regra nova (trips/ordem_da_lista.py) renumera a lista quando o guia é marcado.
As listas já criadas não passam por esse momento de novo — a lista 27, a que o
Fred estava olhando, continuaria com o guia em primeiro na tela e com o número
24 ao lado do nome.

Só mexe em lista QUE TEM equipe técnica: numa lista sem guia não há o que
reorganizar, e reescrever `order_in_list` de todo mundo à toa seria uma linha de
auditoria em cada inscrição do sistema.

A lógica é a mesma de `trips/ordem_da_lista.py::ordenar_com_guia_primeiro`,
escrita aqui com os modelos históricos — é o que uma migração deve fazer para
continuar rodando daqui a dois anos, quando aquele módulo tiver mudado.
"""
import unicodedata

from django.db import migrations


def _sem_acento(valor):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(valor or ''))
                   if unicodedata.category(c) != 'Mn')


def guia_em_primeiro(apps, schema_editor):
    CrewRole = apps.get_model('trips', 'CrewRole')
    ListEnrollment = apps.get_model('trips', 'ListEnrollment')

    guia_ids = {r.id for r in CrewRole.objects.all()
                if _sem_acento(r.name).strip().lower() == 'guia'}

    # As listas que têm alguém com função marcada — as únicas em que a ordem muda.
    listas = set(ListEnrollment.objects.filter(crew_roles__isnull=False)
                 .values_list('passenger_list_id', flat=True))

    for lista_id in listas:
        inscricoes = list(ListEnrollment.objects
                          .filter(passenger_list_id=lista_id)
                          .prefetch_related('crew_roles')
                          .order_by('order_in_list', 'enrolled_at'))
        if not inscricoes:
            continue

        def posto(i):
            papeis = {r.id for r in i.crew_roles.all()}
            if not papeis:
                return 2
            return 0 if (papeis & guia_ids) else 1

        ordenadas = sorted(inscricoes, key=lambda i: (posto(i), i.enrolled_at, i.id))
        mudaram = []
        for nova, inscricao in enumerate(ordenadas):
            if inscricao.order_in_list != nova:
                inscricao.order_in_list = nova
                mudaram.append(inscricao)
        if mudaram:
            ListEnrollment.objects.bulk_update(mudaram, ['order_in_list'])


def nao_desfaz(apps, schema_editor):
    """Não há para onde voltar: a ordem antiga era a de chegada, e ela não foi
    guardada em lugar nenhum. Desfazer não quebra nada — a lista só deixa de ter
    o guia em primeiro na próxima vez que alguém mexer na equipe técnica."""


class Migration(migrations.Migration):

    dependencies = [
        ('trips', '0053_padrao_no_banco'),
    ]

    operations = [
        migrations.RunPython(guia_em_primeiro, nao_desfaz),
    ]
