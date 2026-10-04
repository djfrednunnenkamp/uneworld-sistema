"""NENHUMA TELA PODE PEDIR UMA CONSULTA POR LINHA.

Pedido do Fred (03/10/2026): *"tu pode rodar testes para tentar otimizar o
sistema... ele tem partes que demora muito para carregar"*.

A varredura mediu cada tela no banco dele contando CONSULTAS, e achou três
N+1 — o defeito que ninguém vê no desenvolvimento (onde a tabela tem doze
linhas) e que em produção multiplica pelo tamanho do cadastro:

  · Config › Países          250 consultas → 1   (faltava `select_related` do
                                                  continente, que o serializer
                                                  escreve)
  · Seletor de passageiro    163 consultas → 2   (`gender` fora do `.only()`
                                                  virava campo ADIADO, buscado
                                                  uma vez por linha)
  · Viagens/listas            24 consultas → 15  (três relações de usuário
                                                  buscadas por linha)
  · Painel                    16 consultas → 7   (`enrolled_count` é uma
                                                  propriedade que faz um COUNT
                                                  por lista)

Este teste trava os números. Ele não é sobre o valor exato — é sobre a ORDEM DE
GRANDEZA: um teto que só se ultrapassa voltando a ter N+1. E ele cresce o
cadastro de propósito, porque é isso que separa um N+1 de um custo fixo: com
uma linha só, as duas coisas parecem iguais.

O irmão mais velho deste arquivo é `itineraries/tests_abrir_roteiro_rapido.py`,
que trava a ficha do roteiro pelo mesmo motivo.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from rest_framework.test import APIClient

from agencies.models import Agency
from config_api.models import ConfigContinent, ConfigCountry
from passengers.models import Passenger
from trips.models import PassengerList
from users_api.models import UserPermissions

#: Quantas linhas cada tela recebe no teste. Precisa ser > 1 e bem maior que a
#: folga dos tetos: é a diferença entre "custo fixo" e "uma por linha".
LINHAS = 12


def chefe():
    u = User.objects.create_user('chefe', 'c@x.com', 'pw12345678',
                                 is_staff=True, is_superuser=True)
    UserPermissions.objects.get_or_create(user=u)
    return u


class ConsultasPorTelaTest(TestCase):
    def setUp(self):
        self.client = APIClient(SERVER_NAME='localhost')
        self.client.force_authenticate(chefe())

    def consultas(self, url):
        self.client.get(url, secure=True)          # aquece (permissões, catálogos)
        with CaptureQueriesContext(connection) as q:
            r = self.client.get(url, secure=True)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return len(q.captured_queries)

    # ── Países: era uma consulta por país, para escrever o continente ───────

    def test_a_lista_de_paises_nao_pede_o_continente_de_cada_um(self):
        c = ConfigContinent.objects.create(name='América do Sul')
        for i in range(LINHAS):
            ConfigCountry.objects.create(name=f'País {i}', continent=c)
        n = self.consultas('/api/config/countries/')
        self.assertLessEqual(n, 6, f'{n} consultas para {LINHAS} países — o '
                                   'continente voltou a ser buscado por linha '
                                   '(falta `select_related("continent")`)')

    # ── Seletor: o campo fora do `.only()` vira uma consulta por pessoa ─────

    def test_o_seletor_de_passageiro_nao_pede_o_genero_de_cada_um(self):
        for i in range(LINHAS):
            Passenger.objects.create(first_name=f'P{i}', last_name='TESTE',
                                     gender='Feminino', status='active')
        n = self.consultas('/api/passengers/?para=seletor')
        self.assertLessEqual(n, 6, f'{n} consultas para {LINHAS} pessoas — algum '
                                   'campo que o serializer do seletor mostra '
                                   'ficou fora do `.only()` e virou campo '
                                   'ADIADO, buscado uma vez por linha')

    # ── Viagens: três relações de usuário por linha ─────────────────────────

    def test_a_lista_de_viagens_nao_pede_os_avisados_de_cada_uma(self):
        for i in range(LINHAS):
            PassengerList.objects.create(name=f'Viagem {i}')
        n = self.consultas('/api/trips/lists/')
        self.assertLessEqual(n, 20, f'{n} consultas para {LINHAS} viagens — as '
                                    'relações de notificação voltaram a ser '
                                    'buscadas por linha (falta `prefetch_related`)')

    # ── Painel: um COUNT por lista do cartão ────────────────────────────────

    def test_o_painel_nao_conta_os_inscritos_uma_lista_por_vez(self):
        for i in range(LINHAS):
            PassengerList.objects.create(name=f'Viagem {i}')
        n = self.consultas('/api/dashboard/')
        self.assertLessEqual(n, 14, f'{n} consultas no painel com {LINHAS} listas '
                                    '— a contagem de inscritos voltou a ser uma '
                                    'consulta por lista (use a anotação)')

    # ── E o que já era enxuto continua ──────────────────────────────────────

    def test_as_listagens_grandes_tem_custo_FIXO(self):
        """O número de consultas não pode crescer com o cadastro. É a mesma
        pergunta das de cima, feita de outro jeito: mede com poucas linhas,
        mede com muitas, e compara."""
        alvos = {
            '/api/passengers/': lambda i: Passenger.objects.create(
                first_name=f'X{i}', last_name='Y', status='active'),
            '/api/agencies/': lambda i: Agency.objects.create(
                company_name=f'AG {i}', cnpj=''),
        }
        for url, criar in alvos.items():
            criar(0)
            poucas = self.consultas(url)
            for i in range(1, 25):
                criar(i)
            muitas = self.consultas(url)
            self.assertLessEqual(
                muitas, poucas + 2,
                f'{url}: {poucas} consultas com 1 linha e {muitas} com 25 — '
                'o custo cresce com o cadastro, que é a assinatura de um N+1')
