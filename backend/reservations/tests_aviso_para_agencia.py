"""QUEM RECEBE O COMPROVANTE DA RESERVA — e, sobretudo, quem NÃO recebe.

A regra é uma só, e vale mais do que a comodidade de avisar (23/09/2026):

    a AGÊNCIA só é avisada quando há um RESPONSÁVEL dito.

Ela nasceu do trabalho de verdade: a operadora monta reserva em nome de agência
o tempo todo enquanto ainda está fechando a viagem — segurando lugar, testando
combinação de quarto, remontando o grupo. Cada uma dessas passagens disparava
e-mail para TODOS os usuários da agência, que então ligavam perguntando de uma
reserva que, para eles, ainda não existia.

Dizer o responsável passou a ser o GESTO que significa "isto já é da agência".
Sem ele, a reserva é trabalho interno: o comprovante vai só para quem a fez.
Quando é a própria agência que reserva, o responsável é ela mesma (é o que a
view grava), e por isso quem vendeu continua recebendo.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from agencies.models import Agency, AgencyMember
from itineraries.models import Itinerary
from reservations.enrollment import emails_da_agencia, enviar_comprovante
from reservations.models import Reservation, ReservationRoom


class AvisoDaReservaParaAgenciaTest(TestCase):
    def setUp(self):
        self.ag = Agency.objects.create(name='Agência X')
        self.it = Itinerary.objects.create(name='Cancún', base_currency='USD')
        self.operador = User.objects.create_user(username='op', email='op@uneworld.com',
                                                 password='pw12345678', first_name='Ana')
        self.vendedora = User.objects.create_user(username='vend', email='vend@agencia.com',
                                                  password='pw12345678', first_name='Vera')
        AgencyMember.objects.create(agency=self.ag, user=self.vendedora)
        # Uma segunda pessoa na agência: é ela que mostra a diferença entre
        # "avisar o responsável" e "avisar a agência".
        self.gerente = User.objects.create_user(username='ger', email='ger@agencia.com',
                                                password='pw12345678', first_name='Gil')
        AgencyMember.objects.create(agency=self.ag, user=self.gerente)
        self.reserva = Reservation.objects.create(itinerary=self.it, agency=self.ag,
                                                  created_by=self.operador, pax=2)
        ReservationRoom.objects.create(reservation=self.reserva, kind='terrestre', label='Duplo',
                                       capacity=2, quantity=1, guests=[{'name': 'Fulano'}, {'name': 'Sicrano'}])

    def _destinos(self, mock):
        return sorted(c.args[0] for c in mock.call_args_list)

    def test_SEM_responsavel_a_agencia_NAO_recebe_nada(self):
        """A regra. A operadora segurou lugar sem dizer de quem é: ninguém na
        agência pode ser incomodado por isso."""
        self.assertIsNone(self.reserva.responsible_user)
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        # Só quem fez a reserva, para ter o registro do que segurou.
        self.assertEqual(self._destinos(m), ['op@uneworld.com'])

    def test_com_responsavel_dito_a_agencia_inteira_recebe(self):
        """Dito o responsável, a reserva é da agência — e quem vendeu precisa do
        papel na mão, não só quem foi nomeado."""
        self.reserva.responsible_user = self.vendedora
        self.reserva.save(update_fields=['responsible_user'])
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        self.assertEqual(self._destinos(m), ['ger@agencia.com', 'vend@agencia.com'])
        # Para quem não é o responsável, o texto não o trata por responsável.
        para_agencia = [c for c in m.call_args_list if c.args[0] == 'ger@agencia.com'][0]
        self.assertTrue(para_agencia.kwargs.get('para_agencia'))
        # E o operador que digitou sai da conta: ele não é o responsável.
        self.assertNotIn('op@uneworld.com', self._destinos(m))

    def test_nao_manda_duas_vezes_para_o_mesmo_endereco(self):
        """Agência reservando sozinha: o responsável JÁ é o usuário da agência
        (é o que a view grava), e ele não pode receber a mesma carta duas vezes."""
        self.reserva.created_by = self.vendedora
        self.reserva.responsible_user = self.vendedora
        self.reserva.save(update_fields=['created_by', 'responsible_user'])
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        self.assertEqual(self._destinos(m), ['ger@agencia.com', 'vend@agencia.com'])

    def test_conta_desativada_nao_recebe(self):
        self.vendedora.is_active = False
        self.vendedora.save(update_fields=['is_active'])
        self.assertEqual(emails_da_agencia(self.ag), ['ger@agencia.com'])

    def test_sem_responsavel_e_sem_email_de_quem_fez_nao_sai_carta_nenhuma(self):
        """Antes, ficar sem destinatário fazia a carta cair na agência. Hoje não
        há a quem escrever — e não escrever é a resposta certa."""
        self.operador.email = ''
        self.operador.save(update_fields=['email'])
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            self.assertFalse(enviar_comprovante(self.reserva))
        self.assertEqual(self._destinos(m), [])

    def test_um_email_que_falha_nao_impede_o_outro(self):
        self.reserva.responsible_user = self.vendedora
        self.reserva.save(update_fields=['responsible_user'])
        outra = User.objects.create_user(username='v2', email='outro@agencia.com', password='pw12345678')
        AgencyMember.objects.create(agency=self.ag, user=outra)
        with patch('agenda.email_service.send_reservation_notice',
                   side_effect=[True, Exception('SMTP fora do ar'), True]) as m:
            self.assertTrue(enviar_comprovante(self.reserva))
        self.assertEqual(len(m.call_args_list), 3)

    def test_a_carta_sai_de_verdade_para_os_dois(self):
        """Sem mock nenhum: o caminho inteiro grava um e-mail para cada um.

        Sem Resend/SMTP configurados o envio é simulado e vai só para o registro
        (`EmailLog`) — que é justamente o que prova que a carta foi montada e
        endereçada certo."""
        from agenda.models import EmailLog
        self.reserva.responsible_user = self.vendedora
        self.reserva.save(update_fields=['responsible_user'])
        with self.settings(RESEND_API_KEY='', EMAIL_HOST=''):
            self.assertTrue(enviar_comprovante(self.reserva))
        destinos = sorted(EmailLog.objects.values_list('to', flat=True))
        self.assertEqual(destinos, ['ger@agencia.com', 'vend@agencia.com'])
        # O NOME DO ROTEIRO É MAIÚSCULO desde 23/09/2026 (`Itinerary.save`): é
        # assim que ele sai em tudo o que a casa manda, inclusive no assunto
        # deste e-mail. A comparação segue sendo pelo nome, sem caixa.
        self.assertTrue(all('CANCÚN' in s.upper() for s in EmailLog.objects.values_list('subject', flat=True)))
        # O corpo endereçado à agência não trata o destinatário por responsável.
        da_agencia = EmailLog.objects.get(to='ger@agencia.com')
        self.assertIn('Agência X', da_agencia.html_body)
        self.assertNotIn('com você como', da_agencia.html_body)


class ComprovanteSemQuartoTest(TestCase):
    """A reserva sem unidade própria também manda comprovante.

    Roteiro cujas acomodações vêm do CATÁLOGO não segura estoque, então a reserva
    é gravada sem `ReservationRoom` — e o comprovante saía calado, porque as
    linhas da carta eram montadas só a partir dos quartos. A reserva existe, o
    prazo está correndo: a carta tem de sair.
    """
    def setUp(self):
        self.ag = Agency.objects.create(name='Agência Y')
        self.it = Itinerary.objects.create(name='China', base_currency='USD')
        self.op = User.objects.create_user(username='op2', email='op2@uneworld.com',
                                           password='pw12345678', first_name='Ana')

    def _envios(self, reserva):
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            saiu = enviar_comprovante(reserva)
        return saiu, m.call_args_list

    def test_pessoas_sem_unidade_entram_na_carta(self):
        r = Reservation.objects.create(itinerary=self.it, agency=self.ag, created_by=self.op, pax=2,
                                       list_guests=[{'name': 'Sabrina', 'room': 'Duplo Twin'},
                                                    {'name': 'Frederico', 'room': 'Duplo Twin'}])
        saiu, chamadas = self._envios(r)
        self.assertTrue(saiu)
        linhas = chamadas[0].args[1]
        self.assertEqual([l['name'] for l in linhas], ['Sabrina', 'Frederico'])
        self.assertEqual({l['accommodation'] for l in linhas}, {'Duplo Twin'})
        self.assertEqual(chamadas[0].kwargs['seats'], 2)

    def test_reserva_sem_ninguem_registrado_sai_pelos_lugares(self):
        r = Reservation.objects.create(itinerary=self.it, agency=self.ag, created_by=self.op, pax=3)
        saiu, chamadas = self._envios(r)
        self.assertTrue(saiu)
        self.assertEqual(chamadas[0].kwargs['seats'], 3)
        self.assertEqual(len(chamadas[0].args[1]), 3)

    def test_quartos_e_soltas_juntos_nao_perdem_ninguem(self):
        r = Reservation.objects.create(itinerary=self.it, agency=self.ag, created_by=self.op, pax=3,
                                       list_guests=[{'name': 'Terceira', 'room': ''}])
        ReservationRoom.objects.create(reservation=r, kind='terrestre', label='Duplo', capacity=2,
                                       quantity=1, guests=[{'name': 'Um'}, {'name': 'Dois'}])
        saiu, chamadas = self._envios(r)
        self.assertTrue(saiu)
        self.assertEqual([l['name'] for l in chamadas[0].args[1]], ['Um', 'Dois', 'Terceira'])


class ReservaSemBloqueioAvisaTest(TestCase):
    """De ponta a ponta: reserva num roteiro cujas acomodações vêm do CATÁLOGO.

    Era a diferença entre os dois roteiros do relato — num deles tudo vinha de
    bloqueio (então os quartos, e as pessoas dentro deles, chegavam ao servidor);
    no outro, do catálogo, e a reserva era gravada sem uma pessoa sequer: nada na
    lista de passageiros e nenhum comprovante.
    """
    def setUp(self):
        from rest_framework.test import APIClient
        from users_api.models import UserPermissions
        self.ag = Agency.objects.create(name='Agência Z')
        self.it = Itinerary.objects.create(name='China', base_currency='USD')
        self.op = User.objects.create_user(username='op9', email='op9@uneworld.com',
                                           password='pw12345678', first_name='Ana')
        p = UserPermissions.objects.get_or_create(user=self.op)[0]
        p.reservas_create = True; p.reservas_create_agency = True
        p.reservas_view = True; p.reservas_view_all = True; p.reservas_overbook = True
        p.save()
        self.client = APIClient()
        self.client.force_authenticate(self.op)

    def test_reserva_sem_quarto_de_estoque_manda_o_comprovante(self):
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            r = self.client.post('/api/reservations/', {
                'agency': self.ag.id, 'itinerary': self.it.id,
                'reservation_type': 'sem_pagamento', 'pax': 2,
                'rooms_input': [],      # nada segura estoque: acomodação do catálogo
                'list_guests': [{'name': 'Sabrina', 'room': 'Duplo Twin'},
                                {'name': 'Frederico', 'room': 'Duplo Twin'}],
            }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(m.call_args_list, 'o comprovante não foi enviado')
        linhas = m.call_args_list[0].args[1]
        self.assertEqual([l['name'] for l in linhas], ['Sabrina', 'Frederico'])
        # E as pessoas ficaram registradas na reserva, não se perderam.
        reserva = Reservation.objects.get(pk=r.data['id'])
        self.assertEqual(len(reserva.list_guests), 2)
