"""As viagens de um passageiro — o histórico que estava espalhado nas listas.

"Quantas vezes essa pessoa já viajou com a gente?" é pergunta de balcão, e a
resposta morava em dezenas de listas de passageiros: para montá-la alguém abria
lista por lista procurando o nome. O caminho de volta existe no banco (a
inscrição liga o passageiro à lista, e a lista ao roteiro) — faltava percorrê-lo.

O que este arquivo trava são as decisões que não são óbvias:

  · a situação (já foi / está acontecendo / ainda vai ser) é conta sobre HOJE,
    não campo guardado — e a regra é uma só, compartilhada com a tela dos guias;
  · viagem CANCELADA aparece na lista (quem confere histórico precisa saber que
    houve uma desmarcada) mas não conta como viagem feita;
  · lista apagada não é histórico;
  · e a viagem de outra agência não entra no histórico desta agência, mesmo
    sendo a mesma pessoa.
"""
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency, AgencyMember
from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from trips.services import situacao_da_viagem
from users_api.models import UserPermissions


class SituacaoDaViagemTest(APITestCase):
    """A regra pura, sem banco: ela decide o rótulo de toda linha da tabela."""

    def setUp(self):
        self.hoje = date(2026, 6, 15)

    def test_com_data_no_futuro_a_viagem_ainda_vai_acontecer(self):
        self.assertEqual(situacao_da_viagem(date(2026, 8, 1), date(2026, 8, 10), self.hoje), 'scheduled')

    def test_comecou_e_nao_terminou_esta_acontecendo(self):
        self.assertEqual(situacao_da_viagem(date(2026, 6, 10), date(2026, 6, 20), self.hoje), 'ongoing')
        # O dia de hoje é o primeiro dia: já começou.
        self.assertEqual(situacao_da_viagem(self.hoje, date(2026, 6, 20), self.hoje), 'ongoing')

    def test_terminou_antes_de_hoje_ja_foi(self):
        self.assertEqual(situacao_da_viagem(date(2026, 5, 1), date(2026, 5, 10), self.hoje), 'done')
        # Terminou ontem — já foi.
        self.assertEqual(situacao_da_viagem(date(2026, 6, 1), date(2026, 6, 14), self.hoje), 'done')

    def test_sem_data_de_fim_continua_em_andamento(self):
        """A lista nasce com o roteiro e nem sempre tem as duas datas; sem o fim
        não dá para dizer que acabou."""
        self.assertEqual(situacao_da_viagem(date(2026, 6, 1), None, self.hoje), 'ongoing')

    def test_sem_data_nenhuma_nao_ha_o_que_comparar(self):
        self.assertEqual(situacao_da_viagem(None, None, self.hoje), 'undated')
        self.assertEqual(situacao_da_viagem(None, date(2026, 7, 1), self.hoje), 'undated')


class ViagensDoPassageiroTest(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)

        self.ag = Agency.objects.create(name='Agência A')
        self.outra_ag = Agency.objects.create(name='Agência B')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(self.ag)
        self.hoje = timezone.localdate()

    def _viagem(self, nome, dias_ate_inicio, duracao=7, **extra):
        inicio = self.hoje + timedelta(days=dias_ate_inicio)
        lista = PassengerList.objects.create(
            name=nome, start_date=inicio, end_date=inicio + timedelta(days=duracao),
            category=extra.pop('category', 'Internacional'), list_type=extra.pop('list_type', 'aereo'))
        ListEnrollment.objects.create(passenger_list=lista, passenger=self.pax,
                                      agency=extra.pop('agency', self.ag), **extra)
        return lista

    def _buscar(self, pax=None):
        r = self.client.get(f'/api/passengers/{(pax or self.pax).id}/trips/')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_traz_as_viagens_da_pessoa_da_mais_recente_para_a_mais_antiga(self):
        self._viagem('Chile', -400)
        self._viagem('Portugal', 60)
        self._viagem('México', -30)
        d = self._buscar()
        self.assertEqual([v['name'] for v in d['trips']], ['Portugal', 'México', 'Chile'])
        self.assertEqual(d['total'], 3)

    def test_cada_linha_diz_em_que_pé_a_viagem_está(self):
        self._viagem('Vai acontecer', 30)
        self._viagem('Acontecendo', -2, duracao=10)
        self._viagem('Já foi', -90)
        d = self._buscar()
        situacoes = {v['name']: v['status'] for v in d['trips']}
        self.assertEqual(situacoes['Vai acontecer'], 'scheduled')
        self.assertEqual(situacoes['Acontecendo'], 'ongoing')
        self.assertEqual(situacoes['Já foi'], 'done')

    def test_cancelada_aparece_mas_nao_conta_como_viagem_feita(self):
        """Quem confere histórico precisa ver que houve uma viagem desmarcada —
        e não pode contá-la ao dizer quantas vezes a pessoa viajou."""
        self._viagem('Foi', -60)
        self._viagem('Desmarcada', -50, enrollment_status='cancelado')
        d = self._buscar()
        nomes = [v['name'] for v in d['trips']]
        self.assertIn('Desmarcada', nomes, 'a viagem cancelada tem de aparecer na lista')
        self.assertEqual(d['total'], 1, 'mas o total conta só o que valeu')

    def test_a_conta_do_ano_e_a_de_cada_ano(self):
        self._viagem('Deste ano A', -10)
        self._viagem('Deste ano B', -20)
        # Uma bem no passado, para o ano anterior existir no mapa.
        antiga = self._viagem('De anos atrás', -800)
        d = self._buscar()
        self.assertEqual(d['this_year'], 2)
        self.assertEqual(d['by_year'][str(antiga.start_date.year)], 1)
        self.assertEqual(d['year'], self.hoje.year)

    def test_lista_apagada_nao_e_historico(self):
        lista = self._viagem('Apagada', -30)
        lista.is_deleted = True
        lista.save(update_fields=['is_deleted'])
        self.assertEqual(self._buscar()['total'], 0)

    def test_a_viagem_de_outro_passageiro_nao_entra(self):
        outro = Passenger.objects.create(first_name='Beto', last_name='Lima')
        outro.agencies.add(self.ag)
        lista = PassengerList.objects.create(name='Só do Beto', start_date=self.hoje, end_date=self.hoje)
        ListEnrollment.objects.create(passenger_list=lista, passenger=outro, agency=self.ag)
        self.assertEqual(self._buscar()['total'], 0)

    def test_a_linha_traz_o_que_a_tabela_mostra(self):
        self._viagem('Com tudo', 20, category='Nacional', list_type='terrestre',
                     accommodation='Duplo 101', seat='12A', enrollment_status='confirmado')
        v = self._buscar()['trips'][0]
        self.assertEqual(v['category'], 'Nacional')
        self.assertEqual(v['list_type'], 'terrestre')
        self.assertEqual(v['accommodation'], 'Duplo 101')
        self.assertEqual(v['seat'], '12A')
        self.assertEqual(v['enrollment_status'], 'confirmado')
        self.assertEqual(v['agency_name'], 'Agência A')
        self.assertEqual(v['nights'], 7, 'a duração sai das duas datas')

    def test_viagem_sem_data_nao_derruba_a_conta(self):
        lista = PassengerList.objects.create(name='Sem data ainda')
        ListEnrollment.objects.create(passenger_list=lista, passenger=self.pax, agency=self.ag)
        d = self._buscar()
        self.assertEqual(d['trips'][-1]['status'], 'undated')
        self.assertIsNone(d['trips'][-1]['nights'])


class EscopoDeAgenciaTest(APITestCase):
    """A mesma pessoa pode viajar por duas agências. O histórico de uma não é o
    da outra — senão a agência B descobre, pela ficha, para onde a A levou o
    cliente dela."""

    def setUp(self):
        self.ag_a = Agency.objects.create(name='Agência A')
        self.ag_b = Agency.objects.create(name='Agência B')
        self.pax = Passenger.objects.create(first_name='Ana', last_name='Souza')
        self.pax.agencies.add(self.ag_a, self.ag_b)
        hoje = timezone.localdate()
        for nome, ag in (('Viagem da A', self.ag_a), ('Viagem da B', self.ag_b)):
            lista = PassengerList.objects.create(name=nome, start_date=hoje, end_date=hoje)
            ListEnrollment.objects.create(passenger_list=lista, passenger=self.pax, agency=ag)

        # Quem define o escopo é a FILIAÇÃO do usuário à agência
        # (`user.agency_memberships`), não um campo de permissão.
        self.user_b = User.objects.create_user('ag_b', 'b@x.com', 'pw12345678')
        AgencyMember.objects.create(agency=self.ag_b, user=self.user_b, role='admin')
        perms, _ = UserPermissions.objects.get_or_create(user=self.user_b)
        for chave in ('lists_view', 'passengers_view_basic'):
            if hasattr(perms, chave):
                setattr(perms, chave, True)
        perms.save()

    def test_a_agencia_ve_so_as_viagens_que_ela_fez(self):
        c = APIClient()
        c.force_authenticate(self.user_b)
        r = c.get(f'/api/passengers/{self.pax.id}/trips/')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual([v['name'] for v in r.data['trips']], ['Viagem da B'])

    def test_a_operadora_ve_as_duas(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        c = APIClient()
        c.force_authenticate(u)
        r = c.get(f'/api/passengers/{self.pax.id}/trips/')
        self.assertEqual(sorted(v['name'] for v in r.data['trips']), ['Viagem da A', 'Viagem da B'])
