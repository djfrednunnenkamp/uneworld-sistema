"""OS ANIVERSARIANTES DAS VIAGENS — a conta e a porta.

Pedido do Fred (01/10/2026): um pop-up que responda *"quem faz aniversário
dentro de uma viagem nossa neste mês, e em qual viagem"*.

O que se trava aqui: a conta de "cai dentro da viagem", o recorte do período
(que é sobre a DATA DO ANIVERSÁRIO, não sobre a viagem), quem fica de fora
(cancelado, bloqueio, excluído) e o isolamento da agência — a lista inteira de
uma viagem não pode sair por esta porta para quem só enxerga a própria agência.
"""
from datetime import date

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from passengers.models import Passenger
from trips.aniversarios import aniversario_na_viagem, periodo_do_mes
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions

URL = '/api/trips/lists/aniversariantes/'


class AContaTest(APITestCase):
    def test_diz_o_dia_da_viagem_a_data_e_a_idade(self):
        i = aniversario_na_viagem(date(1957, 4, 4), date(2027, 3, 22), date(2027, 4, 11))
        self.assertEqual((i['dia'], i['total'], i['idade']), (14, 21, 70))
        self.assertEqual(i['data'], date(2027, 4, 4))

    def test_a_partida_e_o_dia_1_e_a_volta_e_o_ultimo(self):
        """Contar do zero deixaria o guia pedindo o bolo na véspera."""
        self.assertEqual(aniversario_na_viagem(date(1980, 3, 22), date(2027, 3, 22), date(2027, 4, 11))['dia'], 1)
        self.assertEqual(aniversario_na_viagem(date(1980, 4, 11), date(2027, 3, 22), date(2027, 4, 11))['dia'], 21)

    def test_fora_da_viagem_nao_conta(self):
        self.assertIsNone(aniversario_na_viagem(date(1980, 4, 12), date(2027, 3, 22), date(2027, 4, 11)))
        self.assertIsNone(aniversario_na_viagem(None, date(2027, 3, 22), date(2027, 4, 11)))
        self.assertIsNone(aniversario_na_viagem(date(1980, 4, 1), None, None))

    def test_29_de_fevereiro_so_na_viagem_que_passa_por_um(self):
        self.assertIsNone(aniversario_na_viagem(date(1996, 2, 29), date(2027, 2, 25), date(2027, 3, 5)))
        self.assertEqual(aniversario_na_viagem(date(1996, 2, 29), date(2028, 2, 25), date(2028, 3, 5))['dia'], 5)

    def test_o_mes_vira_periodo_ate_o_ultimo_dia(self):
        self.assertEqual(periodo_do_mes(2027, 2), (date(2027, 2, 1), date(2027, 2, 28)))
        self.assertEqual(periodo_do_mes(2028, 2), (date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual(periodo_do_mes(2026, 12), (date(2026, 12, 1), date(2026, 12, 31)))


class APortaTest(APITestCase):
    def setUp(self):
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678', is_staff=True, is_superuser=True)
        UserPermissions.objects.get_or_create(user=self.op)
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='AG UM', status='active')
        self.lista = PassengerList.objects.create(name='CHINA', start_date=date(2027, 3, 22),
                                                  end_date=date(2027, 4, 11))
        self.ana = self._inscrever('ANA', date(1957, 4, 4))     # 14º dia, 04/04
        self.bia = self._inscrever('BIA', date(1990, 3, 25))    # 4º dia, 25/03

    def _inscrever(self, nome, nascimento, lista=None, **kw):
        p = Passenger.objects.create(first_name=nome, last_name='T', birth_date=nascimento)
        ListEnrollment.objects.create(passenger_list=lista or self.lista, passenger=p,
                                      agency=kw.pop('agency', self.ag), **kw)
        return p

    def buscar(self, **params):
        r = self.client.get(URL, params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.data

    def test_o_periodo_recorta_pela_DATA_DO_ANIVERSARIO(self):
        """A viagem atravessa março e abril; quem pergunta por abril quer só
        quem faz anos em abril, e não a viagem inteira."""
        d = self.buscar(de='2027-04-01', ate='2027-04-30')
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [self.ana.id])
        d = self.buscar(de='2027-03-01', ate='2027-03-31')
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [self.bia.id])

    def test_a_linha_diz_tudo_que_o_pop_up_mostra(self):
        linha = self.buscar(de='2027-04-01', ate='2027-04-30')['linhas'][0]
        self.assertEqual(linha['data'], '2027-04-04')
        self.assertEqual(linha['dia_da_viagem'], 14)
        self.assertEqual(linha['dias_da_viagem'], 21)
        self.assertEqual(linha['idade'], 70)
        self.assertEqual(linha['lista'], 'CHINA')
        self.assertEqual(linha['agencia'], 'AG UM')

    def test_vem_em_ordem_de_data(self):
        d = self.buscar(de='2027-01-01', ate='2027-12-31')
        self.assertEqual([x['data'] for x in d['linhas']], ['2027-03-25', '2027-04-04'])

    def test_da_para_filtrar_por_viagem(self):
        outra = PassengerList.objects.create(name='MÉXICO', start_date=date(2027, 4, 1),
                                             end_date=date(2027, 4, 10))
        carla = self._inscrever('CARLA', date(1970, 4, 5), lista=outra)
        d = self.buscar(de='2027-04-01', ate='2027-04-30')
        self.assertEqual({x['passageiro_id'] for x in d['linhas']}, {self.ana.id, carla.id})
        d = self.buscar(de='2027-04-01', ate='2027-04-30', listas=str(outra.id))
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [carla.id])

    def test_da_para_filtrar_por_agencia(self):
        """O filtro de agência é do SERVIDOR, e as opções que a tela oferece são
        o cadastro inteiro — quem escolhe uma agência sem aniversariante recebe
        a resposta honesta (nenhum), e não a impressão de que ela não existe."""
        outra = Agency.objects.create(name='AG DOIS', status='active')
        carla = self._inscrever('CARLA', date(1970, 4, 5), agency=outra)
        d = self.buscar(de='2027-04-01', ate='2027-04-30', agencias=str(outra.id))
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [carla.id])
        d = self.buscar(de='2027-04-01', ate='2027-04-30', agencias=str(self.ag.id))
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [self.ana.id])
        vazia = Agency.objects.create(name='SEM NINGUÉM', status='active')
        self.assertEqual(self.buscar(de='2027-04-01', ate='2027-04-30', agencias=str(vazia.id))['total'], 0)

    def test_cancelado_bloqueio_e_excluido_ficam_de_fora(self):
        """Cancelado não viaja; bloqueio é assento sem pessoa; excluído não é."""
        morta = self._inscrever('MORTA', date(1980, 4, 6))
        Passenger.objects.filter(pk=morta.pk).update(is_deleted=True)
        self._inscrever('CANCELADA', date(1980, 4, 7), enrollment_status='cancelado')
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=None, is_block=True,
                                      block_agency='BLOCO')
        d = self.buscar(de='2027-04-01', ate='2027-04-30')
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [self.ana.id])

    def test_a_mesma_pessoa_em_duas_viagens_sai_duas_vezes(self):
        """Ela faz um aniversário só, mas são dois grupos a avisar."""
        outra = PassengerList.objects.create(name='OUTRA', start_date=date(2027, 4, 1),
                                             end_date=date(2027, 4, 10))
        ListEnrollment.objects.create(passenger_list=outra, passenger=self.ana, agency=self.ag)
        d = self.buscar(de='2027-04-01', ate='2027-04-30')
        self.assertEqual(sorted(x['lista'] for x in d['linhas']), ['CHINA', 'OUTRA'])

    def test_sem_periodo_a_porta_recusa(self):
        self.assertEqual(self.client.get(URL).status_code, 400)
        self.assertEqual(self.client.get(URL, {'de': '2027-04-01', 'ate': 'xx'}).status_code, 400)

    def test_periodo_de_varios_anos_funciona(self):
        """Era recusado acima de um ano, e o Fred pede justamente o contrário:
        a viagem de 2029 já está vendida hoje. O custo não é do período (a
        varredura é dos dias DA VIAGEM), então três anos entram."""
        d = self.buscar(de='2026-10-05', ate='2029-10-16')
        # Os dois da viagem de 2027, na ordem em que acontecem (25/03, 04/04).
        self.assertEqual([x['passageiro_id'] for x in d['linhas']], [self.bia.id, self.ana.id])

    def test_periodo_absurdo_e_recusado(self):
        """O teto que sobra barra o pedido que não é pergunta de ninguém."""
        r = self.client.get(URL, {'de': '2000-01-01', 'ate': '2030-01-01'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('dez anos', r.json()['error'])


class AgenciaSoVeOQueEDelaTest(APITestCase):
    def setUp(self):
        self.minha = Agency.objects.create(name='MINHA', status='active')
        self.outra = Agency.objects.create(name='OUTRA', status='active')
        u = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=u)
        perms.lists_view = True
        perms.save()
        AgencyMember.objects.create(agency=self.minha, user=u)
        self.client.force_authenticate(u)
        self.lista = PassengerList.objects.create(name='CHINA', start_date=date(2027, 4, 1),
                                                  end_date=date(2027, 4, 20))
        self.meu = Passenger.objects.create(first_name='MEU', birth_date=date(1980, 4, 5))
        self.dele = Passenger.objects.create(first_name='DELE', birth_date=date(1980, 4, 6))
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.meu, agency=self.minha)
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.dele, agency=self.outra)

    def test_a_lista_inteira_nao_sai_por_esta_porta(self):
        r = self.client.get(URL, {'de': '2027-04-01', 'ate': '2027-04-30'})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.assertEqual([x['passageiro_id'] for x in r.data['linhas']], [self.meu.id])
