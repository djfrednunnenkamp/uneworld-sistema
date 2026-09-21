"""AS INSCRIÇÕES ANTIGAS DE LISTA AÉREA PASSAM A DIZER "BLOQUEIO AÉREO".

Em 18/09/2026 o sistema passou a criar o passageiro de lista aérea já marcado
como `via_bloqueio` (ver `ListEnrollment.save`): é o caso normal — o grupo viaja
no bloco que a operadora comprou, e a exceção é que merece um clique.

As inscrições criadas ANTES disso ficaram no default antigo, `nao_emitida`
("Sem bloqueio"). Elas não estão dizendo "esta pessoa não vem no bloqueio":
estão dizendo que, quando nasceram, não havia como dizer outra coisa. O pop-up
de passagem mal tinha sido usado — três inscrições no sistema inteiro tinham um
valor escolhido à mão.

Isso passou a importar agora que a LISTA AÉREO só imprime quem vem no bloqueio
(`generateListPDF`/`generateListHTML`): sem este acerto, toda lista feita antes
de ontem sairia em branco — e pareceria perda de dado, não regra nova.

O QUE NÃO É TOCADO, de propósito:
  · quem está em `fora_bloqueio` (alguém disse "esse comprou por fora");
  · quem está em `via_bloqueio` (já diz o que queremos);
  · listas TERRESTRES, onde "bloqueio aéreo" não quer dizer nada;
  · inscrições criadas a partir de 18/09, que já nasceram sob a regra nova —
    um `nao_emitida` ali é uma escolha de gente, e escolha de gente fica.
"""
from django.db import migrations

# O dia em que `ListEnrollment.save` passou a marcar `via_bloqueio` sozinho.
REGRA_ENTROU_EM = '2026-09-18'


def marcar(apps, schema_editor):
    ListEnrollment = apps.get_model('trips', 'ListEnrollment')
    n = ListEnrollment.objects.filter(
        passenger_list__list_type='aereo',
        ticket_status='nao_emitida',
        enrolled_at__date__lt=REGRA_ENTROU_EM,
    ).update(ticket_status='via_bloqueio')
    print(f'    inscrições de lista aérea marcadas como bloqueio aéreo: {n}')


def desmarcar(apps, schema_editor):
    """Volta ao default antigo.

    Não dá para distinguir o que esta migração mudou do que já era
    `via_bloqueio` antes dela — por isso o alvo é o mesmo recorte: lista aérea,
    inscrição anterior à regra. Quem foi marcado à mão depois disso não é
    tocado, que é o que importa preservar.
    """
    ListEnrollment = apps.get_model('trips', 'ListEnrollment')
    ListEnrollment.objects.filter(
        passenger_list__list_type='aereo',
        ticket_status='via_bloqueio',
        enrolled_at__date__lt=REGRA_ENTROU_EM,
    ).update(ticket_status='nao_emitida')


class Migration(migrations.Migration):

    dependencies = [
        ('trips', '0048_backfill_base_airports_from_departures'),
    ]

    operations = [
        migrations.RunPython(marcar, desmarcar),
    ]
