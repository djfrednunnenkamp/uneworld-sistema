"""O comprovante da reserva vai para a agência, não só para o responsável.

Quem vendeu precisa do papel na mão. Quando a operadora reserva em nome de uma
agência, o responsável pode ser o operador que digitou — e a agência ficaria sem
notícia da própria venda.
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
        self.reserva = Reservation.objects.create(itinerary=self.it, agency=self.ag,
                                                  created_by=self.operador, pax=2)
        ReservationRoom.objects.create(reservation=self.reserva, kind='terrestre', label='Duplo',
                                       capacity=2, quantity=1, guests=[{'name': 'Fulano'}, {'name': 'Sicrano'}])

    def _destinos(self, mock):
        return sorted(c.args[0] for c in mock.call_args_list)

    def test_a_agencia_recebe_junto_com_o_responsavel(self):
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        self.assertEqual(self._destinos(m), ['op@uneworld.com', 'vend@agencia.com'])
        # Para a agência, o texto não trata o destinatário por responsável.
        para_agencia = [c for c in m.call_args_list if c.args[0] == 'vend@agencia.com'][0]
        self.assertTrue(para_agencia.kwargs.get('para_agencia'))

    def test_nao_manda_duas_vezes_para_o_mesmo_endereco(self):
        """Agência reservando sozinha: o responsável JÁ é o usuário da agência."""
        self.reserva.created_by = self.vendedora
        self.reserva.save(update_fields=['created_by'])
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        self.assertEqual(self._destinos(m), ['vend@agencia.com'])

    def test_conta_desativada_nao_recebe(self):
        self.vendedora.is_active = False
        self.vendedora.save(update_fields=['is_active'])
        self.assertEqual(emails_da_agencia(self.ag), [])

    def test_sem_responsavel_com_email_a_agencia_ainda_recebe(self):
        self.operador.email = ''
        self.operador.save(update_fields=['email'])
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            enviar_comprovante(self.reserva)
        self.assertEqual(self._destinos(m), ['vend@agencia.com'])

    def test_um_email_que_falha_nao_impede_o_outro(self):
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
        with self.settings(RESEND_API_KEY='', EMAIL_HOST=''):
            self.assertTrue(enviar_comprovante(self.reserva))
        destinos = sorted(EmailLog.objects.values_list('to', flat=True))
        self.assertEqual(destinos, ['op@uneworld.com', 'vend@agencia.com'])
        self.assertTrue(all('Cancún' in s for s in EmailLog.objects.values_list('subject', flat=True)))
        # O corpo endereçado à agência não trata o vendedor por responsável.
        da_agencia = EmailLog.objects.get(to='vend@agencia.com')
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
