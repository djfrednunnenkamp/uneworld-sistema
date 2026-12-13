"""A ALERGIA DO PASSAGEIRO — catálogo em Configurações + marca na ficha.

Pedido do Fred (06/10/2026): um campo de alergia na ficha do passageiro, com
lista própria em Configurações (igual às outras: carregar, apagar, CSV, geral e
particular) e a possibilidade de cadastrar uma alergia nova dali mesmo, se a
pessoa tiver permissão.

É lista à parte das necessidades especiais de propósito: necessidade especial é
o que a viagem PROVIDENCIA; alergia é o que a viagem EVITA.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from passengers.models import Passenger
from users_api.models import UserPermissions

from .models import ConfigAllergy


def _permissoes(user, **flags):
    UserPermissions.objects.update_or_create(user=user, defaults=flags)


class CatalogoDeAlergiasTest(APITestCase):
    def setUp(self):
        self.chefe = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.chefe)

    def test_cadastrar_listar_renomear_apagar(self):
        r = self.client.post('/api/config/allergies/', {'name': 'Amendoim'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        ident = r.data['id']

        self.client.post('/api/config/allergies/', {'name': 'Látex'}, format='json')
        nomes = [a['name'] for a in self.client.get('/api/config/allergies/').json()]
        self.assertEqual(nomes, ['Amendoim', 'Látex'])   # em ordem, como as outras listas

        self.client.patch(f'/api/config/allergies/{ident}/', {'name': 'Amendoim e castanhas'}, format='json')
        self.assertEqual(ConfigAllergy.objects.get(pk=ident).name, 'Amendoim e castanhas')

        self.client.delete(f'/api/config/allergies/{ident}/')
        self.assertFalse(ConfigAllergy.objects.filter(pk=ident).exists())

    def test_o_mesmo_nome_nao_entra_duas_vezes(self):
        """Duas grafias da mesma alergia é como a lista perde a serventia."""
        self.client.post('/api/config/allergies/', {'name': 'Pólen'}, format='json')
        r = self.client.post('/api/config/allergies/', {'name': 'Pólen'}, format='json')
        self.assertEqual(r.status_code, 400, r.data)


class QuemPodeMexerNaListaTest(APITestCase):
    """Sem permissão a pessoa VÊ a lista (é preciso para preencher a ficha) mas
    não cadastra, não renomeia e não apaga."""

    def setUp(self):
        self.user = User.objects.create_user('comum', 'comum@x.com', 'Senha!2345')
        self.alergia = ConfigAllergy.objects.create(name='Frutos do mar')
        self.client.force_authenticate(self.user)

    def test_ver_pode(self):
        r = self.client.get('/api/config/allergies/')
        self.assertEqual(r.status_code, 200)

    def test_criar_sem_permissao_nao_pode(self):
        r = self.client.post('/api/config/allergies/', {'name': 'Glúten'}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_apagar_sem_permissao_nao_pode(self):
        r = self.client.delete(f'/api/config/allergies/{self.alergia.id}/')
        self.assertEqual(r.status_code, 403)

    def test_com_a_permissao_de_editar_cria(self):
        """É esta a permissão que acende o + no campo da ficha."""
        _permissoes(self.user, settings_allergies_view=True, settings_allergies_edit=True)
        r = self.client.post('/api/config/allergies/', {'name': 'Glúten'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        # ... e mesmo assim não apaga: apagar é outra permissão.
        self.assertEqual(self.client.delete(f'/api/config/allergies/{self.alergia.id}/').status_code, 403)

    def test_com_a_permissao_de_apagar_apaga(self):
        _permissoes(self.user, settings_allergies_view=True, settings_allergies_delete=True)
        self.assertEqual(self.client.delete(f'/api/config/allergies/{self.alergia.id}/').status_code, 204)


class AlergiaNaFichaTest(APITestCase):
    def setUp(self):
        self.chefe = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.chefe)
        self.amendoim = ConfigAllergy.objects.create(name='Amendoim')
        self.latex = ConfigAllergy.objects.create(name='Látex')

    def test_cadastro_novo_guarda_as_alergias(self):
        r = self.client.post('/api/passengers/', {
            'first_name': 'Ana', 'last_name': 'Souza',
            'allergies': [self.amendoim.id, self.latex.id],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        p = Passenger.objects.get(pk=r.data['id'])
        self.assertEqual({a.name for a in p.allergies.all()}, {'Amendoim', 'Látex'})

    def test_a_ficha_devolve_o_nome_junto(self):
        """A tela mostra o nome; sem isto ela teria de buscar o catálogo inteiro
        só para traduzir os ids."""
        p = Passenger.objects.create(first_name='Bruno', last_name='Lima')
        p.allergies.set([self.amendoim])
        dados = self.client.get(f'/api/passengers/{p.id}/').json()
        self.assertEqual(dados['allergies'], [self.amendoim.id])
        self.assertEqual(dados['allergies_data'], [{'id': self.amendoim.id, 'name': 'Amendoim'}])

    def test_salvar_outra_parte_da_ficha_nao_apaga_a_alergia(self):
        """O PATCH que não fala de alergia não é um PATCH que apagou a alergia —
        e a ficha do passageiro salva sozinha, em pedaços, enquanto se digita."""
        p = Passenger.objects.create(first_name='Carla', last_name='Dias')
        p.allergies.set([self.amendoim])
        self.client.patch(f'/api/passengers/{p.id}/', {'profession': 'Professora'}, format='json')
        self.assertEqual([a.name for a in p.allergies.all()], ['Amendoim'])

    def test_lista_vazia_apaga_de_verdade(self):
        """Tirar a última alergia é uma correção legítima — e tem de pegar."""
        p = Passenger.objects.create(first_name='Davi', last_name='Reis')
        p.allergies.set([self.amendoim, self.latex])
        self.client.patch(f'/api/passengers/{p.id}/', {'allergies': []}, format='json')
        self.assertEqual(list(p.allergies.all()), [])

    def test_apagar_a_alergia_do_catalogo_nao_apaga_o_passageiro(self):
        p = Passenger.objects.create(first_name='Eva', last_name='Nunes')
        p.allergies.set([self.amendoim, self.latex])
        self.client.delete(f'/api/config/allergies/{self.amendoim.id}/')
        p.refresh_from_db()
        self.assertEqual([a.name for a in p.allergies.all()], ['Látex'])
