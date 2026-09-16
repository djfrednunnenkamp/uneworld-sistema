"""O SITE CABE INTEIRO.

Link de reserva, de afiliado ou de página de hotel com parâmetros de campanha
passa fácil de 300 caracteres — e os campos de site paravam em 200, 300 ou 500:
a API recusava o cadastro (ou a importação com IA falhava no meio) por causa do
tamanho do endereço. Agora todo campo de site aceita até 2000 caracteres.

Os testes gravam um endereço de 1500 caracteres pelos caminhos que o sistema usa
(API do hotel do roteiro e do catálogo, e o cadastro da agência) e conferem que
ele volta inteiro.
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from agencies.models import Agency
from config_api.models import (AIConnector, BusMap, ConfigBoat, ConfigHotel,
                               ConfigMaritimeCompany, OperatingCompany)
from itineraries.models import Itinerary, ItineraryBoat, ItineraryHotel

SITE_LONGO = 'https://www.hotel-exemplo.com.br/reserva?' + '&'.join(f'p{i}=valor{i:04d}' for i in range(120))
SITE_LONGO = (SITE_LONGO + 'x' * 1500)[:1500]


class SiteLongoTest(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_superuser(username='zz_site@teste.local', email='zz_site@teste.local', password='x')
        self.client.force_authenticate(self.user)
        self.roteiro = Itinerary.objects.create(name='ZZ Site longo')

    def test_todo_campo_de_site_aceita_2000(self):
        campos = [
            (ItineraryHotel, 'website'), (ItineraryBoat, 'website'), (ConfigHotel, 'website'),
            (ConfigBoat, 'website'), (BusMap, 'website'), (OperatingCompany, 'website'),
            (ConfigMaritimeCompany, 'website'), (Agency, 'website'), (AIConnector, 'url'),
        ]
        for modelo, campo in campos:
            with self.subTest(modelo=modelo.__name__):
                self.assertGreaterEqual(modelo._meta.get_field(campo).max_length, 2000)

    def test_hotel_do_roteiro_grava_o_site_inteiro(self):
        self.assertGreater(len(SITE_LONGO), 500)
        r = self.client.post('/api/itineraries/hotels/', {
            'itinerary': self.roteiro.id, 'name': 'Hotel Site Longo', 'website': SITE_LONGO,
        }, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        self.assertEqual(ItineraryHotel.objects.get(pk=r.data['id']).website, SITE_LONGO)

    def test_hotel_do_catalogo_grava_o_site_inteiro(self):
        r = self.client.post('/api/config/hotels/', {'name': 'ZZ Hotel Catálogo Site', 'website': SITE_LONGO}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        self.assertEqual(ConfigHotel.objects.get(pk=r.data['id']).website, SITE_LONGO)

    def test_agencia_grava_o_site_inteiro(self):
        agencia = Agency.objects.create(name='ZZ Agência Site')
        r = self.client.patch(f'/api/agencies/{agencia.id}/', {'website': SITE_LONGO}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        agencia.refresh_from_db()
        self.assertEqual(agencia.website, SITE_LONGO)
