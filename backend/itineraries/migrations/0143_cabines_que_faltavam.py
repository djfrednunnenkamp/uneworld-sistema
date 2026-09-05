"""Traz para os roteiros as cabines que o veículo ganhou depois de entrar neles.

Até agora a cópia só acontecia quando o veículo era adicionado ao roteiro. Quem
cadastrava o trem, colocava no roteiro e só DEPOIS criava os setores ficava com
um roteiro sem cabine nenhuma — e sem cabine o custo de trem não tem o que
oferecer. O sistema passou a levar cabine nova aos roteiros que já usam o
veículo (config_api/signals.py); esta migração faz o mesmo com o que já existe.

É ADITIVA: só cria o que falta. Nada é renomeado nem apagado — isso continua
sendo pedido explícito, no botão "⇄ Cabines dos veículos".
"""
from django.db import migrations


def trazer_o_que_falta(apps, schema_editor):
    ItineraryBoat = apps.get_model('itineraries', 'ItineraryBoat')
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')
    ConfigAccommodation = apps.get_model('config_api', 'ConfigAccommodation')

    globais = list(ConfigAccommodation.objects.filter(itinerary__isnull=True))
    for vinculo in ItineraryBoat.objects.exclude(config_boat__isnull=True).select_related('config_boat'):
        setores = []   # (nome que vale, nomes pelos quais ele já pode estar lá)
        for s in ConfigBoatSector.objects.filter(boat_id=vinculo.config_boat_id).select_related('equivalent'):
            nome = s.equivalent.name if s.equivalent_id else s.name
            if nome and not any(nome == n for n, _ in setores):
                setores.append((nome, {nome, s.name}))
        if not setores:
            continue
        ocupacoes = list(ConfigAccommodation.objects.filter(itinerary_id=vinculo.itinerary_id)) or globais
        if not ocupacoes:
            continue
        kind = vinculo.kind or 'navio'
        existentes = {((c.category or '').strip(), c.name) for c in
                      ConfigShipCabin.objects.filter(itinerary_id=vinculo.itinerary_id, kind=kind)}
        novas = [ConfigShipCabin(itinerary_id=vinculo.itinerary_id, kind=kind, category=nome,
                                 name=a.name, capacity=a.capacity, is_couple=a.is_couple)
                 for nome, apelidos in setores for a in ocupacoes
                 if not any((apelido, a.name) in existentes for apelido in apelidos)]
        if novas:
            ConfigShipCabin.objects.bulk_create(novas)


class Migration(migrations.Migration):
    dependencies = [
        ('itineraries', '0142_alter_itineraryinventoryblock_kind'),
        ('config_api', '0135_remove_configshipcabin_uniq_roteiro_cabin_and_more'),
    ]
    operations = [migrations.RunPython(trazer_o_que_falta, migrations.RunPython.noop)]
