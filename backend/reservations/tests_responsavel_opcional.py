"""O RESPONSÁVEL NA AGÊNCIA É OPCIONAL — e é ele que liga o e-mail.

Pedido do Fred (23/09/2026), sobre a liquidez do trabalho: a operadora monta
reserva em nome de agência o tempo todo enquanto ainda está fechando a viagem —
segurando lugar, testando combinação de quarto, remontando o grupo. Exigir um
responsável ali é obrigar a dizer de quem é a reserva quando ela ainda não é de
ninguém; e, pior, cada uma dessas passagens disparava e-mail para TODOS os
usuários da agência, que ligavam perguntando de uma reserva que, para eles, não
existia.

As duas coisas são o mesmo gesto, e é por isso que andam no mesmo arquivo:

    dizer o responsável = "isto já é da agência" = a agência é avisada
    não dizer          = trabalho interno       = ninguém de fora sabe

Este teste percorre o caminho inteiro PELA API, que é onde as duas regras se
encontram: a reserva é aceita sem responsável (nada de 400), as linhas que ela
cria na lista de passageiros nascem sem responsável, e nenhum e-mail sai para a
agência. E o contrário: com responsável dito, tudo isso acontece.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency, AgencyMember
from itineraries.models import Itinerary
from reservations.models import Reservation
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class ResponsavelOpcionalTest(TestCase):
    def setUp(self):
        self.op = User.objects.create_user(username='op', email='op@uneworld.com',
                                           password='pw12345678', first_name='Ana')
        p = UserPermissions.objects.get_or_create(user=self.op)[0]
        p.reservas_create = True; p.reservas_create_agency = True
        p.reservas_view = True; p.reservas_view_all = True
        p.lists_edit = True; p.lists_view = True; p.lists_passengers_add = True
        p.save()
        self.ag = Agency.objects.create(name='Agência X')
        self.vend = User.objects.create_user(username='vend', email='vend@agencia.com',
                                             password='pw12345678', first_name='Vera')
        AgencyMember.objects.create(agency=self.ag, user=self.vend)
        self.gerente = User.objects.create_user(username='ger', email='ger@agencia.com',
                                                password='pw12345678', first_name='Gil')
        AgencyMember.objects.create(agency=self.ag, user=self.gerente)
        self.it = Itinerary.objects.create(name='Cancún', base_currency='USD')
        self.pl = PassengerList.objects.create(name='Cancún · Outubro')
        self.pl.roteiros.add(self.it)
        self.client = APIClient()
        self.client.force_authenticate(self.op)

    def _reservar(self, **extra):
        """Reserva pela API, como a tela faz. Devolve (resposta, destinos do e-mail)."""
        corpo = {
            'itinerary': self.it.id, 'agency': self.ag.id, 'reservation_type': 'sem_pagamento',
            'pax': 2, 'list_guests': [{'name': 'Fulano'}, {'name': 'Sicrano'}],
        }
        corpo.update(extra)
        with patch('agenda.email_service.send_reservation_notice', return_value=True) as m:
            r = self.client.post('/api/reservations/', corpo, format='json')
        return r, sorted(c.args[0] for c in m.call_args_list)

    # ── A reserva é aceita sem responsável ──────────────────────────────────
    def test_reservar_sem_responsavel_e_aceito(self):
        r, _ = self._reservar()
        self.assertEqual(r.status_code, 201, r.data)
        res = Reservation.objects.get(pk=r.data['id'])
        self.assertIsNone(res.responsible_user, 'ninguém foi nomeado, e isso é legítimo')

    def test_reservar_sem_responsavel_NAO_avisa_a_agencia(self):
        """O ponto do pedido: nenhum usuário da agência pode ser incomodado."""
        _, destinos = self._reservar()
        self.assertNotIn('vend@agencia.com', destinos)
        self.assertNotIn('ger@agencia.com', destinos)
        # Quem fez fica com o registro do que segurou.
        self.assertEqual(destinos, ['op@uneworld.com'])

    def test_as_linhas_da_lista_nascem_SEM_responsavel(self):
        """A inscrição não pode herdar "quem digitou" como responsável: o aviso
        de assentos da lista escreve para o responsável de cada linha, e a
        operadora receberia carta por um grupo que ela só estava montando."""
        r, _ = self._reservar()
        linhas = ListEnrollment.objects.filter(reservation_id=r.data['id'])
        self.assertTrue(linhas.exists(), 'a reserva tem de chegar à lista de qualquer jeito')
        self.assertEqual(list(linhas.values_list('responsible_user', flat=True)), [None] * linhas.count())

    # ── Dito o responsável, tudo muda ───────────────────────────────────────
    def test_com_responsavel_a_agencia_recebe_e_a_linha_guarda_quem_e(self):
        r, destinos = self._reservar(responsible_user=self.vend.id)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(destinos, ['ger@agencia.com', 'vend@agencia.com'])
        linhas = ListEnrollment.objects.filter(reservation_id=r.data['id'])
        self.assertEqual(set(linhas.values_list('responsible_user', flat=True)), {self.vend.id})

    def test_responsavel_de_fora_da_agencia_continua_recusado(self):
        """Opcional não é "qualquer um": nomear alguém de outra agência mandaria
        o comprovante da venda para quem não tem nada com ela."""
        estranho = User.objects.create_user(username='x', email='x@outra.com', password='pw12345678')
        r, destinos = self._reservar(responsible_user=estranho.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn('responsible_user', r.data)
        self.assertEqual(destinos, [])

    # ── A agência reservando para si continua recebendo ─────────────────────
    def test_a_agencia_reservando_sozinha_continua_avisada(self):
        """Ela não escolhe responsável na tela — a view grava ela mesma —, e é
        assim que este caminho continua avisando quem vendeu."""
        p = UserPermissions.objects.get_or_create(user=self.vend)[0]
        p.reservas_create = True; p.reservas_view = True
        p.save()
        self.client.force_authenticate(self.vend)
        r, destinos = self._reservar()
        self.assertEqual(r.status_code, 201, r.data)
        res = Reservation.objects.get(pk=r.data['id'])
        self.assertEqual(res.responsible_user_id, self.vend.id)
        self.assertEqual(destinos, ['ger@agencia.com', 'vend@agencia.com'])
