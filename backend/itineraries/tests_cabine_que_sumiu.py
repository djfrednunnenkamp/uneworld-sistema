"""Cabine apagada no meio do caminho não pode impedir de SALVAR o roteiro.

As linhas de acomodação são derivadas dos preços e guardam o que importa
(rótulo, capacidade, valor) em campos próprios; `ship_cabin` e
`accommodation_type` são ponteiros para mostrar foto e nome do cadastro.

Só que cabine some: o repuxe do navio FUNDE duas cabines numa (é justamente o
ponto de correlacionar), e quem estava com o roteiro aberto continua com a
antiga na tela. Salvar nessa situação respondia

    {"accommodation_lines": {"ship_cabin": ["Pk inválido \"294\" - objeto não existe."]}}

e o roteiro INTEIRO não salvava — um erro de banco na cara de quem só queria
guardar o trabalho, e sem saída: recarregar a página perdia o que estava
editado. O banco já trata esse caso com `on_delete=SET_NULL`; aqui é a mesma
regra, um passo antes.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigAccommodation, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryAccommodationLine
from users_api.models import UserPermissions


class CabineQueSumiuTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.it = Itinerary.objects.create(
            name='Roteiro com cabine', start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=40), base_currency='BRL')
        self.cabine = ConfigShipCabin.objects.create(itinerary=self.it, kind='navio',
                                                    category='Varanda', name='Single', capacity=1)
        self.acom = ConfigAccommodation.objects.create(name='Single', capacity=1)

    def _salvar(self, linhas):
        return self.client.patch(f'/api/itineraries/{self.it.id}/',
                                 {'accommodation_lines': linhas}, format='json')

    def test_cabine_que_existe_continua_gravando_a_referencia(self):
        r = self._salvar([{'ship_cabin': self.cabine.id, 'accommodation_label': 'Varanda — Single',
                           'capacity': 1, 'value_per_person': '100.00', 'taxes': '0.00'}])
        self.assertEqual(r.status_code, 200, r.data)
        linha = ItineraryAccommodationLine.objects.get(itinerary=self.it)
        self.assertEqual(linha.ship_cabin_id, self.cabine.id)

    def test_cabine_apagada_no_meio_do_caminho_nao_derruba_o_salvamento(self):
        morta = self.cabine.id
        self.cabine.delete()
        r = self._salvar([{'ship_cabin': morta, 'accommodation_label': 'Varanda — Single',
                           'capacity': 1, 'value_per_person': '100.00', 'taxes': '0.00'}])
        self.assertEqual(r.status_code, 200, r.data)
        linha = ItineraryAccommodationLine.objects.get(itinerary=self.it)
        # A linha continua valendo: o que ela mostra (nome, capacidade, valor) é dela.
        self.assertIsNone(linha.ship_cabin_id)
        self.assertEqual(linha.accommodation_label, 'Varanda — Single')
        self.assertEqual(str(linha.value_per_person), '100.00')

    def test_o_mesmo_vale_para_o_tipo_de_acomodacao(self):
        morto = self.acom.id
        self.acom.delete()
        r = self._salvar([{'accommodation_type': morto, 'accommodation_label': 'Single',
                           'capacity': 1, 'value_per_person': '90.00', 'taxes': '0.00'}])
        self.assertEqual(r.status_code, 200, r.data)
        linha = ItineraryAccommodationLine.objects.get(itinerary=self.it)
        self.assertIsNone(linha.accommodation_type_id)

    def test_id_sem_sentido_continua_sendo_erro(self):
        """Perdoar o que sumiu não é perdoar qualquer coisa: um id que nunca
        poderia existir é engano de quem chamou, e engano calado vira dado
        errado gravado."""
        r = self._salvar([{'ship_cabin': 'abacaxi', 'accommodation_label': 'X',
                           'capacity': 1, 'value_per_person': '10.00', 'taxes': '0.00'}])
        self.assertEqual(r.status_code, 400)
