"""O destaque do dia — a isca que vira atalho na página do roteiro.

"Dia do parque", "Show noturno": duas palavras que dizem o que aquele dia tem de
especial. Na vitrine elas viram pílulas clicáveis que levam direto ao dia, então
o servidor manda também o ENDEREÇO do dia (`anchor`) — a regra é uma só, e não
cada tela inventando a sua.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from itineraries.models import Itinerary, ItineraryDay
from users_api.models import UserPermissions


class DestaqueDoDiaTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Orlando em família')

    def test_o_destaque_e_gravado_e_volta_com_o_endereco_do_dia(self):
        r = self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada', 'highlight': 'Dia do parque'}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        dia = r.json()['days'][0]
        self.assertEqual(dia['highlight'], 'Dia do parque')
        self.assertEqual(dia['anchor'], 'dia-1')
        self.assertEqual(ItineraryDay.objects.get(itinerary=self.rot).highlight, 'Dia do parque')

    def test_dia_sem_destaque_continua_valendo(self):
        r = self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada'}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.json()['days'][0]['highlight'], '')

    def test_o_destaque_entra_na_foto_publicada(self):
        """É a foto (published_data) que a vitrine lê — se o destaque não
        estivesse nela, o atalho existiria só dentro do sistema."""
        self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada', 'highlight': 'Dia do parque'}],
        }, format='json')
        r = self.client.post(f'/api/itineraries/{self.rot.id}/publish/')
        self.assertIn(r.status_code, (200, 201), getattr(r, 'data', None))
        self.rot.refresh_from_db()
        dias = (self.rot.published_data or {}).get('days') or []
        self.assertTrue(dias, 'a foto publicada não trouxe os dias')
        self.assertEqual(dias[0]['highlight'], 'Dia do parque')
        self.assertEqual(dias[0]['anchor'], 'dia-1')
