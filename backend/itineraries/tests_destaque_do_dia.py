"""Os destaques do dia — as iscas que viram atalhos na página do roteiro.

"Dia do parque", "Show noturno": um dia pode ter vários. São TEXTOS do próprio
dia, sem cadastro por trás — eles nascem da viagem que se está montando, e
obrigar a cadastrar antes de escrever atravanca quem está no meio do trabalho.
O servidor manda junto o ENDEREÇO do dia (`anchor`): a regra é uma só, e não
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

    def salvar(self, dia):
        return self.client.patch(f'/api/itineraries/{self.rot.id}/', {'days': [dia]}, format='json')

    def test_um_dia_pode_ter_varios_destaques(self):
        r = self.salvar({'day_number': 1, 'title': 'Chegada',
                         'highlights': ['Dia do parque', 'Show noturno']})
        self.assertEqual(r.status_code, 200, r.data)
        dia = r.json()['days'][0]
        self.assertEqual(dia['highlights'], ['Dia do parque', 'Show noturno'])
        self.assertEqual(dia['anchor'], 'dia-1')
        self.assertEqual(ItineraryDay.objects.get(itinerary=self.rot).highlights,
                         ['Dia do parque', 'Show noturno'])

    def test_a_lista_chega_limpa(self):
        """Espaço sobrando, vazio e repetido (mesmo com outra caixa) não entram —
        na vitrine cada item vira um atalho, e atalho repetido é ruído."""
        r = self.salvar({'day_number': 1, 'title': 'Chegada',
                         'highlights': ['  Dia   do parque ', 'DIA DO PARQUE', 'Show noturno']})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.json()['days'][0]['highlights'], ['Dia do parque', 'Show noturno'])

    def test_tirar_um_destaque_tira_so_ele(self):
        self.salvar({'day_number': 1, 'title': 'Chegada', 'highlights': ['Dia do parque', 'Show noturno']})
        dia_id = ItineraryDay.objects.get(itinerary=self.rot).id
        r = self.salvar({'id': dia_id, 'day_number': 1, 'title': 'Chegada', 'highlights': ['Dia do parque']})
        self.assertEqual(r.json()['days'][0]['highlights'], ['Dia do parque'])

    def test_dia_sem_destaque_continua_valendo(self):
        r = self.salvar({'day_number': 1, 'title': 'Chegada'})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.json()['days'][0]['highlights'], [])

    def test_os_destaques_entram_na_foto_publicada(self):
        """É a foto (published_data) que a vitrine lê — se os destaques não
        estivessem nela, os atalhos existiriam só dentro do sistema."""
        self.salvar({'day_number': 1, 'title': 'Chegada', 'highlights': ['Dia do parque']})
        r = self.client.post(f'/api/itineraries/{self.rot.id}/publish/')
        self.assertIn(r.status_code, (200, 201), getattr(r, 'data', None))
        self.rot.refresh_from_db()
        dias = (self.rot.published_data or {}).get('days') or []
        self.assertTrue(dias, 'a foto publicada não trouxe os dias')
        self.assertEqual(dias[0]['highlights'], ['Dia do parque'])
        self.assertEqual(dias[0]['anchor'], 'dia-1')

    def test_salvar_sem_o_campo_nao_apaga_os_destaques(self):
        """A tela salvava os dias SEM `highlights` e o servidor lia a ausência como
        lista vazia: o destaque sumia a cada Salvar. Quem não manda o campo não
        pediu para apagar — o dia mantém o que tinha."""
        r = self.salvar({'day_number': 1, 'title': 'Chegada', 'highlights': ['Dia do parque']})
        dia_id = r.data['days'][0]['id']
        self.salvar({'id': dia_id, 'day_number': 1, 'title': 'Chegada a Orlando'})
        dia = ItineraryDay.objects.get(pk=dia_id)
        self.assertEqual(dia.title, 'Chegada a Orlando')
        self.assertEqual(dia.highlights, ['Dia do parque'])
