"""A cabine oferecida no roteiro é a DELE — nunca o catálogo de Configurações.

O custo de navio ("Aplica a › Navio") escolhe entre as cabines que vieram dos
navios daquele roteiro. Listar com `?for=` cai no catálogo quando o roteiro
ainda não tem cabine própria, e aí o custo passava a oferecer cabine de navio
que o roteiro nem usa; `?itinerary=` responde só o que é do roteiro.

E a cópia de um roteiro nasce com as cabines do original: sem isso o roteiro
duplicado ficava sem cabine nenhuma — que foi como o catálogo apareceu na tela.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigAccommodation, ConfigBoat, ConfigFlightClass, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryBoat
from users_api.models import UserPermissions


class CabinesDoRoteiroTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)

        # Catálogo de Configurações (itinerary=None): o que NÃO pode vazar pro roteiro.
        ConfigShipCabin.objects.create(name='Varanda Premium')
        ConfigShipCabin.objects.create(name='bbb')

        self.rot = Itinerary.objects.create(name='Primavera na Europa')
        navio = ConfigBoat.objects.create(name='A-ROSA BRAVA')
        ItineraryBoat.objects.create(itinerary=self.rot, config_boat=navio, name='A-ROSA BRAVA')
        ConfigAccommodation.objects.create(itinerary=self.rot, name='Duplo Casal', capacity=2)
        ConfigShipCabin.objects.create(itinerary=self.rot, category='Cabine Externa', name='Duplo Casal', capacity=2)
        ConfigFlightClass.objects.create(itinerary=self.rot, name='Executiva')

    def nomes(self, params):
        r = self.client.get('/api/config/ship-cabins/', params)
        self.assertEqual(r.status_code, 200, r.data)
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados
        return sorted(f"{c['category']}|{c['name']}" for c in linhas)

    def test_o_roteiro_responde_so_as_cabines_dele(self):
        self.assertEqual(self.nomes({'itinerary': self.rot.id}), ['Cabine Externa|Duplo Casal'])

    def test_roteiro_sem_cabine_nao_recebe_o_catalogo(self):
        vazio = Itinerary.objects.create(name='Cópia sem cabine')
        self.assertEqual(self.nomes({'itinerary': vazio.id}), [])
        # `for=` é a regra "substituir" (cai no global) — é justamente por isso
        # que a tela do roteiro não a usa para cabine.
        self.assertIn('|Varanda Premium', self.nomes({'for': vazio.id}))

    def test_duplicar_leva_os_tipos_do_roteiro(self):
        r = self.client.post(f'/api/itineraries/{self.rot.id}/duplicate/', {}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        copia = r.json()['id']
        self.assertEqual(self.nomes({'itinerary': copia}), ['Cabine Externa|Duplo Casal'])
        self.assertEqual(
            list(ConfigAccommodation.objects.filter(itinerary_id=copia).values_list('name', flat=True)),
            ['Duplo Casal'])
        self.assertEqual(
            list(ConfigFlightClass.objects.filter(itinerary_id=copia).values_list('name', flat=True)),
            ['Executiva'])
        # e o original continua com as suas (a cópia não roubou nem moveu nada)
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=self.rot).count(), 1)


class ListaInteiraTest(TestCase):
    """A lista de cabines do roteiro vem INTEIRA — sem paginação escondendo o fim.

    A ordenação de `ConfigShipCabin` começa pelo veículo ('navio' antes de
    'trem'), e a paginação padrão da API é de 20. Num roteiro com navio e trem,
    as 20 primeiras eram todas de navio: o custo de trem abria sem cabine
    nenhuma para oferecer, e nada na tela dizia que faltava página.
    """
    def setUp(self):
        u = User.objects.create_user('op2', 'op2@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.rot = Itinerary.objects.create(name='Navio e trem')
        for i in range(24):
            ConfigShipCabin.objects.create(itinerary=self.rot, kind='navio', category=f'Cabine {i:02d}', name='Duplo', capacity=2)
        for i in range(3):
            ConfigShipCabin.objects.create(itinerary=self.rot, kind='trem', category=f'Vagão {i}', name='Duplo', capacity=2)

    def test_o_trem_nao_fica_atras_da_paginacao(self):
        r = self.client.get('/api/config/ship-cabins/', {'itinerary': self.rot.id})
        self.assertEqual(r.status_code, 200, r.data)
        dados = r.json()
        linhas = dados['results'] if isinstance(dados, dict) else dados
        self.assertEqual(len(linhas), 27)
        self.assertEqual(sum(1 for c in linhas if c['kind'] == 'trem'), 3)
