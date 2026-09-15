"""A migração 0160 tira a classe aérea só de quem não é aéreo."""
import importlib

from django.apps import apps as django_apps
from django.test import TestCase

from config_api.models import ConfigFlightClass
from .models import Itinerary, ItineraryCostItem, ItineraryDeparture

mig = importlib.import_module('itineraries.migrations.0160_tirar_classe_aerea_de_custo_nao_aereo')


class ClasseSoNoAereoTest(TestCase):
    def test_tira_do_terrestre_e_mantem_no_aereo(self):
        it = Itinerary.objects.create(name='ZZ Classe')
        classe = ConfigFlightClass.objects.create(name='ZZ Eco', itinerary=it, is_default=True)
        saida = ItineraryDeparture.objects.create(itinerary=it, order=0)
        mk = lambda **k: ItineraryCostItem.objects.create(itinerary=it, flight_class=classe, **k)
        hotel = mk(description='Hotel Lisboa', category='Hospedagem')
        guia = mk(description='Guia', category='Outros')
        aereo = mk(description='Aéreo GRU-LIS', category='Aéreo')
        aereo_outros = mk(description='Passagem do guia', category='Outros')
        com_saida = mk(description='Trecho', category='Outros', flight_departure=saida)
        mig.tirar_classe(django_apps, None)
        for c in (hotel, guia, aereo, aereo_outros, com_saida):
            c.refresh_from_db()
        self.assertIsNone(hotel.flight_class_id)
        self.assertIsNone(guia.flight_class_id)
        self.assertEqual(aereo.flight_class_id, classe.id)
        self.assertEqual(aereo_outros.flight_class_id, classe.id)
        self.assertEqual(com_saida.flight_class_id, classe.id)
