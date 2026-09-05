"""Liga cada cabine do roteiro à cabine do veículo de onde ela veio.

Retroativo: o vínculo passou a existir agora, e as linhas antigas só tinham o
NOME para se reconhecerem. Aqui elas são casadas pelo nome que hoje carregam —
o do setor do veículo ou, quando ele está correlacionado, o do catálogo. O que
não casar fica sem vínculo e continua funcionando pelo nome, como antes.
"""
from django.db import migrations


def ligar(apps, schema_editor):
    ItineraryBoat = apps.get_model('itineraries', 'ItineraryBoat')
    ConfigShipCabin = apps.get_model('config_api', 'ConfigShipCabin')
    ConfigBoatSector = apps.get_model('config_api', 'ConfigBoatSector')

    for vinculo in ItineraryBoat.objects.exclude(config_boat__isnull=True):
        kind = vinculo.kind or 'navio'
        setores = ConfigBoatSector.objects.filter(boat_id=vinculo.config_boat_id).select_related('equivalent')
        # nome que a linha do roteiro carrega -> setor de origem
        porNome = {}
        for s in setores:
            for nome in {s.name.strip(), (s.equivalent.name.strip() if s.equivalent_id else '')}:
                if nome:
                    porNome.setdefault(nome, s.id)
        if not porNome:
            continue
        for linha in ConfigShipCabin.objects.filter(itinerary_id=vinculo.itinerary_id, kind=kind, source_sector__isnull=True):
            setor_id = porNome.get((linha.category or '').strip())
            if setor_id:
                linha.source_sector_id = setor_id
                linha.save(update_fields=['source_sector'])


class Migration(migrations.Migration):
    dependencies = [
        ('config_api', '0136_configshipcabin_source_sector'),
        ('itineraries', '0143_cabines_que_faltavam'),
    ]
    operations = [migrations.RunPython(ligar, migrations.RunPython.noop)]
