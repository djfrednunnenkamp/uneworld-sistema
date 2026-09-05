"""Os destaques do dia — as iscas que viram atalhos na página do roteiro.

"Dia do parque", "Show noturno": um dia pode ter vários, e eles se repetem entre
roteiros — por isso vêm de um catálogo, e não de texto solto (senão "Dia do
parque" e "dia no parque" viram dois atalhos para a mesma coisa). O servidor
manda junto o ENDEREÇO do dia (`anchor`): a regra é uma só, e não cada tela
inventando a sua.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigDayHighlight
from itineraries.models import Itinerary, ItineraryDay
from users_api.models import UserPermissions


class DestaqueDoDiaTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Orlando em família')

    def test_um_dia_pode_ter_varios_destaques(self):
        parque = ConfigDayHighlight.objects.create(name='Dia do parque')
        show   = ConfigDayHighlight.objects.create(name='Show noturno')
        r = self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada', 'highlights': [parque.id, show.id]}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        dia = r.json()['days'][0]
        self.assertEqual({h['name'] for h in dia['highlights_data']}, {'Dia do parque', 'Show noturno'})
        self.assertEqual(dia['anchor'], 'dia-1')
        self.assertEqual(ItineraryDay.objects.get(itinerary=self.rot).highlights.count(), 2)

    def test_tirar_um_destaque_tira_so_ele(self):
        parque = ConfigDayHighlight.objects.create(name='Dia do parque')
        show   = ConfigDayHighlight.objects.create(name='Show noturno')
        self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada', 'highlights': [parque.id, show.id]}],
        }, format='json')
        dia_id = ItineraryDay.objects.get(itinerary=self.rot).id
        r = self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'id': dia_id, 'day_number': 1, 'title': 'Chegada', 'highlights': [parque.id]}],
        }, format='json')
        self.assertEqual([h['name'] for h in r.json()['days'][0]['highlights_data']], ['Dia do parque'])

    def test_dia_sem_destaque_continua_valendo(self):
        r = self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada'}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.json()['days'][0]['highlights_data'], [])

    def test_o_destaque_e_criado_no_ato_pelo_roteiro(self):
        """Quem monta o roteiro percebe que falta um destaque na hora de usá-lo —
        e cria dali mesmo, como nas datas especiais."""
        r = self.client.post('/api/config/day-highlights/', {'name': 'Dia livre'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(ConfigDayHighlight.objects.filter(name='Dia livre').exists())

    def test_os_destaques_entram_na_foto_publicada(self):
        """É a foto (published_data) que a vitrine lê — se os destaques não
        estivessem nela, os atalhos existiriam só dentro do sistema."""
        parque = ConfigDayHighlight.objects.create(name='Dia do parque')
        self.client.patch(f'/api/itineraries/{self.rot.id}/', {
            'days': [{'day_number': 1, 'title': 'Chegada', 'highlights': [parque.id]}],
        }, format='json')
        r = self.client.post(f'/api/itineraries/{self.rot.id}/publish/')
        self.assertIn(r.status_code, (200, 201), getattr(r, 'data', None))
        self.rot.refresh_from_db()
        dias = (self.rot.published_data or {}).get('days') or []
        self.assertTrue(dias, 'a foto publicada não trouxe os dias')
        self.assertEqual([h['name'] for h in dias[0]['highlights_data']], ['Dia do parque'])
        self.assertEqual(dias[0]['anchor'], 'dia-1')
