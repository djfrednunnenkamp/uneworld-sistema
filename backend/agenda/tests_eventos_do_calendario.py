"""Eventos criados à mão no calendário (CalendarEvent) + aniversários da equipe.

O contrato que estes testes seguram:
- o PRIVADO é de quem criou — não vaza para colega nenhum;
- o 'todos' aparece para a casa inteira, mas só o dono (ou superusuário) edita
  e exclui;
- as datas têm as duas regras de sanidade (fim >= começo);
- o aniversário de quem é da equipe (birth_date no usuário interno) sai na
  coleta como 'staff_birthday'.
"""
from datetime import date

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions

from .models import CalendarEvent

CRIAR  = '/api/agenda/custom-events/'
EVENTO = '/api/agenda/custom-events/{}/'
AGENDA = '/api/agenda/events/'


def _com_calendario(username):
    u = User.objects.create_user(username, password='x')
    perms, _ = UserPermissions.objects.get_or_create(user=u)
    perms.calendar_view = True
    perms.save(update_fields=['calendar_view'])
    return u


class EventosDoCalendarioTest(APITestCase):
    def setUp(self):
        self.ana  = _com_calendario('ana')
        self.beto = _com_calendario('beto')

    def _agenda(self, user, start='2026-10-01', end='2026-10-31'):
        self.client.force_authenticate(user)
        r = self.client.get(AGENDA, {'start': start, 'end': end})
        self.assertEqual(r.status_code, 200)
        return [e for e in r.data['events'] if e['type'] == 'custom']

    def test_privado_e_so_de_quem_criou(self):
        self.client.force_authenticate(self.ana)
        r = self.client.post(CRIAR, {'title': 'Dentista', 'date': '2026-10-10'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data['visibility'], 'privado')   # o padrão é privado
        self.assertEqual([e['title'] for e in self._agenda(self.ana)], ['Dentista'])
        self.assertEqual(self._agenda(self.beto), [])

    def test_todos_aparece_para_a_casa_mas_so_o_dono_mexe(self):
        self.client.force_authenticate(self.ana)
        r = self.client.post(CRIAR, {
            'title': 'Reunião geral', 'kind': 'reuniao', 'visibility': 'todos',
            'date': '2026-10-15', 'start_time': '14:00', 'end_time': '15:00',
            'location': 'Sala grande', 'description': 'Fechamento do mês.',
        }, format='json')
        self.assertEqual(r.status_code, 201)
        ev_id = r.data['id']

        do_beto = self._agenda(self.beto)
        self.assertEqual(len(do_beto), 1)
        self.assertEqual(do_beto[0]['title'], 'Reunião geral')
        self.assertEqual(do_beto[0]['start_time'], '14:00')
        self.assertEqual(do_beto[0]['location'], 'Sala grande')
        self.assertFalse(do_beto[0]['editable'])            # vê, mas não é dele

        # O colega não altera nem apaga…
        self.client.force_authenticate(self.beto)
        self.assertEqual(self.client.patch(EVENTO.format(ev_id), {'title': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(EVENTO.format(ev_id)).status_code, 403)

        # …o dono, sim.
        self.client.force_authenticate(self.ana)
        r = self.client.patch(EVENTO.format(ev_id), {'title': 'Reunião geral (nova sala)'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.delete(EVENTO.format(ev_id)).status_code, 204)
        self.assertFalse(CalendarEvent.objects.filter(pk=ev_id).exists())

    def test_superusuario_e_a_vassoura(self):
        ev = CalendarEvent.objects.create(created_by=self.ana, title='Órfão', date=date(2026, 10, 20), visibility='todos')
        chefe = User.objects.create_superuser('chefe', password='x')
        self.client.force_authenticate(chefe)
        self.assertEqual(self.client.delete(EVENTO.format(ev.id)).status_code, 204)

    def test_fim_antes_do_comeco_nao_entra(self):
        self.client.force_authenticate(self.ana)
        r = self.client.post(CRIAR, {'title': 'x', 'date': '2026-10-10', 'end_date': '2026-10-09'}, format='json')
        self.assertEqual(r.status_code, 400)
        r = self.client.post(CRIAR, {'title': 'x', 'date': '2026-10-10',
                                     'start_time': '15:00', 'end_time': '14:00'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_evento_de_varios_dias_cobre_o_intervalo(self):
        self.client.force_authenticate(self.ana)
        r = self.client.post(CRIAR, {'title': 'Feira', 'date': '2026-09-29', 'end_date': '2026-10-02'}, format='json')
        self.assertEqual(r.status_code, 201)
        # A janela pedida começa DEPOIS do início do evento — ele aparece mesmo assim.
        self.assertEqual([e['title'] for e in self._agenda(self.ana, '2026-10-01', '2026-10-31')], ['Feira'])

    def test_aniversario_da_equipe_sai_na_coleta(self):
        perms = UserPermissions.objects.get(user=self.ana)
        perms.birth_date = date(1990, 10, 12)
        perms.save(update_fields=['birth_date'])
        self.client.force_authenticate(self.beto)
        r = self.client.get(AGENDA, {'start': '2026-10-01', 'end': '2026-10-31'})
        self.assertEqual(r.status_code, 200)
        aniversarios = [e for e in r.data['events'] if e['type'] == 'staff_birthday']
        self.assertEqual(len(aniversarios), 1)
        self.assertIn('ana', aniversarios[0]['title'])
        self.assertEqual(aniversarios[0]['start'], '2026-10-12')
