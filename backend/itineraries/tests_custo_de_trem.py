"""O custo de TREM é o de navio com outro vocabulário — e o mesmo desligamento.

Os dois usam a mesma cabine (`ConfigShipCabin`, separada pelo `kind`), então
quem decide se o custo entra na conta é o veículo da cabine. Sem cabine (o
serviço de bordo), quem decide é a CATEGORIA — e era aí que o trem escapava:
'Transporte ferroviário' não era olhado, e o custo entrava no preço mesmo com o
trem desligado.
"""
from django.test import TestCase

from config_api.models import ConfigShipCabin
from itineraries import pricing
from itineraries.models import Itinerary, ItineraryCostItem, ItineraryPricingConfig


class CustoDeTremTest(TestCase):
    def _roteiro(self, **flags):
        it = Itinerary.objects.create(name='Europa de trem', base_currency='EUR', **flags)
        ItineraryPricingConfig.objects.create(itinerary=it, base_pax=2, margin_mode='percent', margin_percent=100)
        cabine = ConfigShipCabin.objects.create(kind='trem', name='Primeira Classe', capacity=2)
        mk = lambda **k: ItineraryCostItem.objects.create(itinerary=it, **k)
        mk(description='Seguro', category='seguro', cost_type='per_person', unit_value=100)
        mk(description='Cabine do trem', category='Transporte ferroviário', cost_type='per_person',
           unit_value=900, ship_cabin=cabine)
        mk(description='Serviço de bordo', category='Transporte ferroviário', cost_type='per_person', unit_value=50)
        return it

    def test_com_trem_ligado_a_cabine_e_o_bordo_entram(self):
        res = pricing.compute(self._roteiro(has_trem=True))
        rows = {r['accommodation']: r for r in res['table']}
        self.assertEqual(rows['Primeira Classe']['accommodation_kind'], 'cabin')
        # comum = seguro + serviço de bordo (o bordo não tem cabine: vale para todos)
        self.assertEqual(str(res['summary']['common_per_person']), '150.00')
        self.assertEqual(str(rows['Primeira Classe']['cost_per_person']), '1050.00')   # 150 + 900

    def test_com_trem_desligado_tudo_dele_fica_de_fora(self):
        res = pricing.compute(self._roteiro(has_trem=False))
        self.assertFalse(any(r.get('accommodation_kind') == 'cabin' for r in res['table']))
        self.assertEqual(str(res['summary']['common_per_person']), '100.00')   # só o seguro

    def test_o_navio_nao_liga_o_trem_nem_o_contrario(self):
        # Um roteiro marítimo não traz de volta os custos do trem: são transportes
        # diferentes, cada um com o seu interruptor.
        res = pricing.compute(self._roteiro(has_barco=True))
        self.assertEqual(str(res['summary']['common_per_person']), '100.00')
