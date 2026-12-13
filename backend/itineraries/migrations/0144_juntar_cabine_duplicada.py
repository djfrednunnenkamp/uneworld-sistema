"""Junta as cabines que o roteiro ganhou em DUPLICATA ao renomear a cabine.

Enquanto a linha do roteiro só se reconhecia pelo nome, renomear a cabine no
catálogo deixava a linha antiga com o nome velho e a cópia seguinte criava outra
com o novo: duas linhas para a MESMA cabine do veículo — as duas no seletor de
custo, e o valor lançado preso na velha.

Aqui só se desfaz esse estrago: linhas com a MESMA cabine de origem e a mesma
ocupação viram uma só. Fica a que tem o nome que vale hoje; o que apontava para
a outra (custo, contrato, reserva, bloqueio, linha de acomodação) é repontado
antes de ela ser apagada. Nada mais é renomeado — mudar o nome de um roteiro
continua sendo pedido explícito, no pop-up de cabines.
"""
from django.db import migrations

# Quem aponta para a cabine. `related_name='+'` esconde essas relações da
# varredura automática do Django, então aqui elas vão listadas.
APONTAM = [
    ('contracts', 'ContractAccommodationLine', 'ship_cabin'),
    ('contracts', 'ContractGuest', 'ship_cabin'),
    ('itineraries', 'ItineraryAccommodationLine', 'ship_cabin'),
    ('itineraries', 'ItineraryCostItem', 'ship_cabin'),
    ('itineraries', 'ItineraryInventoryBlock', 'ship_cabin'),
    ('reservations', 'ReservationRoom', 'ship_cabin'),
]


def juntar(apps, schema_editor):
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')
    modelos = []
    for app, modelo, campo in APONTAM:
        try:
            modelos.append((apps.get_model(app, modelo), campo))
        except LookupError:
            # Modelo que ainda não existe neste ponto do histórico (ou que saiu
            # do sistema): não há o que repontar nele.
            continue

    alvo = {}   # setor -> nome que vale hoje
    for s in ConfigBoatSector.objects.select_related('equivalent'):
        alvo[s.id] = (s.equivalent.name if s.equivalent_id else s.name).strip()

    grupos = {}
    for c in ConfigShipCabin.objects.filter(itinerary__isnull=False, source_sector__isnull=False):
        grupos.setdefault((c.itinerary_id, c.kind, c.source_sector_id, c.name.strip()), []).append(c)

    for (_, _, setor_id, _), linhas in grupos.items():
        if len(linhas) < 2:
            continue
        nome = alvo.get(setor_id)
        fica = next((c for c in linhas if (c.category or '').strip() == nome), linhas[0])
        for c in linhas:
            if c.pk == fica.pk:
                continue
            for Modelo, campo in modelos:
                Modelo.objects.filter(**{campo: c}).update(**{campo: fica})
            c.delete()


class Migration(migrations.Migration):
    dependencies = [
        ('itineraries', '0143_cabines_que_faltavam'),
        ('config_api', '0137_ligar_cabine_ao_setor'),
    ]
    operations = [migrations.RunPython(juntar, migrations.RunPython.noop)]
