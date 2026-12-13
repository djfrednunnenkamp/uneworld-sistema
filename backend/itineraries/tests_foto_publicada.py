"""Guarda: nada do roteiro fica fora da FOTO publicada.

O selo "Público · pendente" é decidido pelo FRONT, comparando a foto publicada
com o estado de agora. Isso tem uma consequência que não é óbvia: o que a foto
NÃO guarda não vira só "não aparece na lista de alterações" — vira o contrário
do que se espera. O servidor acende o selo ao mexer (`_touch_unpublished`), o
front compara, não vê diferença nenhuma naquilo que a foto ignora, e APAGA o
selo. Foi o que acontecia com o rodoviário: trocar o ônibus do roteiro, as
cidades de partida ou os trechos deixava a tela dizendo "publicado".

Por isso o teste é sobre COBERTURA, não sobre um caso: toda coleção pendurada no
roteiro entra na foto (pelo serializer do roteiro ou pelo `_pricing_snapshot`),
ou está aqui embaixo dita como "não é conteúdo publicado", com o motivo. Modelo
novo pendurado no roteiro quebra este teste até alguém decidir de que lado ele
fica.
"""
from django.test import TestCase

from itineraries.models import Itinerary
from itineraries.views import _pricing_snapshot
from itineraries.serializers import ItinerarySerializer


# Coleção do roteiro → chave onde ela aparece na foto dos VALORES.
NA_FOTO_DE_VALORES = {
    'ItineraryPricingConfig':      'config',
    'ItineraryCostItem':           'cost_items',
    'ItineraryInventoryBlock':     'inventory_blocks',
    'ItineraryHotel':              'hotels',
    'ItineraryBoat':               'boats',           # navio E trem (o `kind` separa)
    'ItineraryBus':                'buses',
    'ItineraryTerrestreDeparture': 'terrestre_departures',
    'ItineraryDeparture':          'departures',
    'ItineraryCurrencyRate':       'currency_rates',
}

# Coleção que já vai no próprio serializer do roteiro (published_data).
NO_SERIALIZER_DO_ROTEIRO = {
    'ItineraryDay':                'days',
    'ItineraryMapPoint':           'map_points',
    'ItineraryImage':              'images',
    'ItineraryPromotion':          'promotions',   # agenda dos anexos: decide o que a agência vê
    'ItineraryAccommodationLine':  'accommodation_lines',
}

# O que NÃO é conteúdo publicado — e por quê.
FORA_DA_FOTO = {
    'Contract':                'contrato é venda, não conteúdo do roteiro',
    'Reservation':             'reserva é venda',
    'ItineraryDraft':          'rascunho por usuário, o oposto do publicado',
    'ItineraryDocument':       'arquivos de trabalho, não vão para o site',
    'ItineraryDocumentFolder': 'pastas dos arquivos de trabalho',
    'Lead':                    'contato deixado no site sobre o roteiro, não conteúdo dele',
}


def _colecoes_do_roteiro():
    """Nome de todo model pendurado no roteiro (1-N ou 1-1)."""
    return {f.related_model.__name__ for f in Itinerary._meta.get_fields()
            if f.one_to_many or f.one_to_one}


class FotoPublicadaTest(TestCase):
    def setUp(self):
        self.it = Itinerary.objects.create(name='Foto', base_currency='USD')

    def test_toda_colecao_do_roteiro_tem_lado_escolhido(self):
        conhecidas = set(NA_FOTO_DE_VALORES) | set(NO_SERIALIZER_DO_ROTEIRO) | set(FORA_DA_FOTO)
        sobrando = sorted(_colecoes_do_roteiro() - conhecidas)
        self.assertEqual(sobrando, [], 'Coleção nova do roteiro sem lado definido: '
                                       'entra na foto (itineraries/views.py::_pricing_snapshot '
                                       'e no diff do front) ou vai para FORA_DA_FOTO com o motivo: '
                                       + ', '.join(sobrando))

    def test_a_foto_dos_valores_traz_todas_as_chaves(self):
        foto = _pricing_snapshot(self.it)
        faltando = sorted(k for k in NA_FOTO_DE_VALORES.values() if k not in foto)
        self.assertEqual(faltando, [], f'_pricing_snapshot não devolve: {faltando}')

    def test_o_serializer_do_roteiro_traz_as_outras(self):
        dados = ItinerarySerializer(self.it).data
        faltando = sorted(k for k in NO_SERIALIZER_DO_ROTEIRO.values() if k not in dados)
        self.assertEqual(faltando, [], f'ItinerarySerializer não devolve: {faltando}')

    def test_rodoviario_entra_na_foto_com_o_que_foi_escolhido(self):
        """O caso que faltava: ônibus, cidades de partida e trechos."""
        from config_api.models import BusMap, ConfigCity, ConfigState, ConfigCountry
        from itineraries.models import ItineraryBus, ItineraryTerrestreDeparture, ItineraryTerrestreLeg
        mapa = BusMap.objects.create(label='Executivo 42')
        pais = ConfigCountry.objects.create(name='Brasil', code='BR')
        estado = ConfigState.objects.create(country=pais, name='Rio Grande do Sul')
        cidade = ConfigCity.objects.create(state=estado, name='Gramado')
        ItineraryBus.objects.create(itinerary=self.it, bus_map=mapa, name='Executivo 42')
        dep = ItineraryTerrestreDeparture.objects.create(itinerary=self.it, city=cidade)
        ItineraryTerrestreLeg.objects.create(departure=dep, service_number='1042')

        foto = _pricing_snapshot(self.it)
        self.assertEqual([b['name'] for b in foto['buses']], ['Executivo 42'])
        self.assertEqual(len(foto['terrestre_departures']), 1)
        self.assertEqual([l['service_number'] for l in foto['terrestre_legs']], ['1042'])


"""Segunda guarda: campo NOVO na foto dos valores precisa entrar no diff do front.

O diff que decide o selo mora no outro repositório (Uni_Front,
`utils/alteracoesDoRoteiro.js`), então nenhum teste daqui consegue conferir se
ele foi atualizado. O que este teste consegue fazer — e é o que importa — é
AVISAR na hora: acrescentar um campo gravável num destes serializers quebra
aqui, com a instrução de acrescentar também lá. Sem isso, o campo novo entra na
foto, o front não o compara, e mexer nele passa a APAGAR o selo em vez de
acendê-lo (foi assim com metade do item de custo e da configuração do cálculo).
"""

CAMPOS_NA_FOTO = {
    'ItineraryPricingConfigSerializer': {
        'base_pax', 'min_pax', 'max_pax', 'free_pax', 'free_mode', 'rounding_mode',
        'rounding_value', 'margin_mode', 'margin_percent', 'final_fee_percent',
        'min_margin_percent', 'notes', 'price_overrides', 'contract_accommodations',
        'reserva_online_percent', 'pagamento_imediato_percent', 'reserva_operadora_percent',
        'reservation_deadline_hours',
        # `reservation_defaults` é só leitura (o resumo do que vale hoje) — o
        # diff do front o mostra, mas ninguém grava nele.
    },
    'ItineraryCostItemSerializer': {
        'itinerary', 'description', 'category', 'supplier', 'cost_type', 'currency',
        'unit_value', 'exchange_rate', 'quantity', 'basis', 'occupancy', 'nights',
        'rateio_rule', 'rateio_qty', 'flight_departure', 'terrestre_departure',
        'accommodation_type', 'accommodation_capacity', 'is_fee', 'fee_capacities',
        'optional_id', 'optional_label', 'ship_cabin', 'flight_segment', 'flight_class',
        'tax_kind', 'tax_value', 'tax_name', 'payment_method', 'due_date',
        'payment_schedule', 'included_in_price', 'is_active', 'order', 'notes',
    },
    'ItineraryInventoryBlockSerializer': {
        'itinerary', 'kind', 'quantity', 'terrestre_company', 'accommodations', 'bus_map',
        'ship_cabin', 'airline', 'flight_class', 'notes', 'order', 'is_active',
    },
    'ItineraryBusSerializer': {
        'itinerary', 'bus_map', 'name', 'departure_city', 'return_city', 'notes', 'order',
    },
    'ItineraryBoatSerializer': {
        'kind', 'itinerary', 'config_boat', 'config_boat_linked', 'name', 'website',
        'check_in', 'check_out', 'order',
    },
    'ItineraryHotelSerializer': {
        'itinerary', 'config_hotel', 'config_hotel_linked', 'stars', 'name', 'city',
        'check_in', 'check_out', 'address', 'phone', 'website', 'notes', 'order',
    },
}


class CampoNovoAvisaODiffTest(TestCase):
    def test_campos_gravaveis_continuam_os_mesmos(self):
        from itineraries import serializers as s
        problemas = []
        for nome, esperados in CAMPOS_NA_FOTO.items():
            atuais = {n for n, f in getattr(s, nome)().fields.items() if not f.read_only}
            novos, sumidos = sorted(atuais - esperados), sorted(esperados - atuais)
            if novos:
                problemas.append(f'{nome}: campo(s) novo(s) {novos}')
            if sumidos:
                problemas.append(f'{nome}: campo(s) que sumiram {sumidos}')
        self.assertEqual(problemas, [],
                         'A foto dos valores mudou. Acrescente o campo no diff do front '
                         '(Uni_Front/src/utils/alteracoesDoRoteiro.js — COST_FIELDS, CFG_FIELDS, '
                         'BUS_FIELDS, BOAT_FIELDS, HOTEL_FIELDS ou blockFieldDiffs) e atualize '
                         'CAMPOS_NA_FOTO aqui: ' + '; '.join(problemas))
