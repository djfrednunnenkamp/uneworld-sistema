"""Aeroportos base das listas: traz também as saídas da aba Voo do roteiro.

Até aqui a lista só copiava o campo `airports` do roteiro. Roteiro que declarou
de onde o grupo parte pela aba Voo (o caso comum: CWB, POA, GIG…) deixava a
lista sem aeroporto base nenhum, e o pop-up "Local de embarque" do passageiro
abria sem os botões de escolha rápida.

A sincronização já foi corrigida, mas ela só roda quando o roteiro é salvo — as
listas que já existem ficariam esperando por isso. Aqui elas são acertadas de
uma vez. Só ACRESCENTA: nada que a lista já tenha é removido.
"""
from django.db import migrations


def backfill(apps, schema_editor):
    PassengerList = apps.get_model('trips', 'PassengerList')

    for pl in PassengerList.objects.filter(is_deleted=False).prefetch_related('roteiros'):
        roteiro = pl.roteiros.first()
        if roteiro is None:
            continue
        saidas = [d.airport_id for d in roteiro.departures.order_by('order', 'id') if d.airport_id]
        if not saidas:
            continue
        atuais = set(pl.default_airports.values_list('id', flat=True))
        faltando = [a for a in saidas if a not in atuais]
        if faltando:
            pl.default_airports.add(*faltando)
        # Roteiro que sai de UM lugar só tem, sim, um padrão para a lista; com
        # várias saídas o embarque é por passageiro e o padrão fica indefinido.
        total = atuais | set(saidas)
        if pl.default_airport_id is None and len(total) == 1:
            pl.default_airport_id = next(iter(total))
            pl.save(update_fields=['default_airport'])


class Migration(migrations.Migration):
    dependencies = [('trips', '0047_alter_listenrollment_connection_ticket_status_and_more')]
    # Não há o que desfazer: a migração só soma aeroportos que o roteiro já
    # declara. Remover às cegas apagaria escolha de quem organiza a lista.
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
