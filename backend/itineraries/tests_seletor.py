"""O seletor de roteiro buscando no SERVIDOR (`?para=seletor`).

A linha da listagem carrega capa, países, continentes, agências compartilhadas
e a foto publicada — dezenas de KB por roteiro para o contrato desenhar um nome
numa lista suspensa. `?para=seletor` devolve id, nome e slug, e aceita `?q=`
além do `?search=` de sempre.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions
from .models import Itinerary

BASE = '/api/itineraries/'


class SeletorDeRoteiroTests(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', password='pw12345678')
        UserPermissions.objects.update_or_create(user=u, defaults={'roteiros_view': True})
        self.client.force_authenticate(user=u)
        self.mexico = Itinerary.objects.create(name='México Colonial', base_currency='USD',
                                               status='ativo')
        self.grecia = Itinerary.objects.create(name='Grécia dos Sonhos', base_currency='EUR',
                                               status='ativo')

    def _linhas(self, **params):
        r = self.client.get(BASE, {'para': 'seletor', **params})
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()['results']

    def test_a_linha_do_seletor_e_so_id_nome_e_slug(self):
        linha = next(i for i in self._linhas() if i['id'] == self.mexico.id)
        self.assertEqual(set(linha), {'id', 'name', 'slug'})
        # O nome do roteiro é gravado em MAIÚSCULO (ver `tests_nome_em_maiusculo`).
        self.assertEqual(linha['name'], 'MÉXICO COLONIAL')
        self.assertTrue(linha['slug'])

    def test_o_seletor_nao_carrega_o_peso_da_listagem(self):
        linha = self._linhas()[0]
        for campo in ('cover', 'countries_data', 'continent_names', 'shared_agencies_data',
                      'pub_name', 'created_at'):
            self.assertNotIn(campo, linha)

    def test_busca_por_q_ignorando_acento(self):
        self.assertEqual({i['id'] for i in self._linhas(q='mexico')}, {self.mexico.id})
        self.assertEqual({i['id'] for i in self._linhas(q='grecia')}, {self.grecia.id})

    def test_com_acento_tambem_acha(self):
        self.assertEqual({i['id'] for i in self._linhas(q='México')}, {self.mexico.id})

    def test_search_continua_valendo(self):
        self.assertEqual({i['id'] for i in self._linhas(search='mexico')}, {self.mexico.id})

    def test_a_resposta_e_paginada(self):
        corpo = self.client.get(BASE, {'para': 'seletor', 'page_size': 1}).json()
        self.assertEqual(corpo['count'], 2)
        self.assertEqual(len(corpo['results']), 1)

    def test_a_listagem_normal_continua_inteira(self):
        """A regra de ouro: `?para=seletor` é um caminho NOVO; quem chama a
        listagem de sempre recebe o que sempre recebeu."""
        linha = self.client.get(BASE).json()['results'][0]
        for campo in ('cover', 'countries_data', 'status', 'is_published', 'created_at'):
            self.assertIn(campo, linha)

    def test_sem_permissao_nao_ve_nem_pelo_seletor(self):
        outro = User.objects.create_user('curioso', password='pw12345678')
        UserPermissions.objects.update_or_create(user=outro, defaults={})
        self.client.force_authenticate(user=outro)
        self.assertEqual(self.client.get(BASE, {'para': 'seletor'}).status_code, 403)
