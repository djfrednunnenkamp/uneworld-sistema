"""Guarda: e-mail novo nasce com botão, ligado, e some de quem não pode vê-lo.

Três coisas se quebram sozinhas com o tempo, e cada uma delas tem um teste aqui:

1. Alguém escreve um e-mail novo e ninguém pode recusá-lo — ele passa a sair
   para sempre, e quem não quer aprende a filtrar no provedor.
2. Alguém inverte o padrão sem perceber, e o sistema fica mudo até cada pessoa
   descobrir uma tela de preferências.
3. Alguém manda um aviso sobre passageiro para quem não pode ver passageiro.
"""
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from agenda.catalogo_de_emails import EMAILS
from agenda.models import CalendarPreference, EmailLog
from agenda.preferencias_de_email import (POR_CHAVE, PREF_POR_TIPO, PREFERENCIAS,
                                          TIPOS_SEM_FILTRO, aplicar_mapa,
                                          filtrar_destinatarios, para_o_front,
                                          pode_receber)

User = get_user_model()


def _pessoa(email, **perms):
    from users_api.models import UserPermissions
    u = User.objects.create_user(username=email, email=email, password='x')
    UserPermissions.objects.update_or_create(user=u, defaults=perms)
    return User.objects.select_related('permissions').get(pk=u.pk)


class ACaixaCobreTudoTest(TestCase):
    def test_todo_e_mail_do_catalogo_tem_dono(self):
        """Nenhum e-mail sai sem um botão que o governe."""
        orfaos = []
        for item in EMAILS:
            pref = item.get('preferencia')
            chaves = (pref,) if isinstance(pref, str) else tuple(pref or ())
            if not chaves:
                orfaos.append(f"{item['chave']}: sem 'preferencia'")
                continue
            for c in chaves:
                if c not in POR_CHAVE:
                    orfaos.append(f"{item['chave']}: preferência '{c}' não existe")
        self.assertEqual(orfaos, [],
                         'E-mail sem botão de ligar/desligar. Acrescente a preferência em '
                         'agenda/preferencias_de_email.py e aponte para ela no catálogo: '
                         + ', '.join(orfaos))

    def test_nao_sobra_botao_sem_e_mail(self):
        usadas = set()
        for item in EMAILS:
            pref = item.get('preferencia')
            usadas.update((pref,) if isinstance(pref, str) else tuple(pref or ()))
        sobrando = sorted(set(POR_CHAVE) - usadas)
        self.assertEqual(sobrando, [], f'botão que não liga e-mail nenhum: {sobrando}')

    def test_todo_tipo_de_e_mail_do_log_tem_preferencia(self):
        """O `email_type` é por onde o filtro reconhece de quem é o e-mail."""
        tipos = {t for t, _ in EmailLog.EMAIL_TYPES} - set(TIPOS_SEM_FILTRO)
        fora = sorted(tipos - set(PREF_POR_TIPO))
        self.assertEqual(fora, [], f'tipo de e-mail sem preferência: {fora}')

    def test_tudo_nasce_ligado(self):
        desligados = [p['chave'] for p in PREFERENCIAS if not p['padrao']]
        self.assertEqual(desligados, [],
                         'E-mail que nasce desligado. A regra da casa é o contrário: '
                         'chega tudo, e quem não quer desliga.')

    def test_o_que_sai_sempre_diz_por_que(self):
        sem_motivo = [p['chave'] for p in PREFERENCIAS if p['sempre'] and not p['motivo'].strip()]
        self.assertEqual(sem_motivo, [], f'e-mail sem botão e sem explicação: {sem_motivo}')


class QuemRecebeTest(TestCase):
    def setUp(self):
        self.ana = _pessoa('ana@exemplo.com', lists_view=True, passengers_view_full=True,
                           calendar_view=True)

    def test_quem_nunca_abriu_a_tela_recebe_tudo(self):
        self.assertFalse(CalendarPreference.objects.filter(user=self.ana).exists())
        for p in PREFERENCIAS:
            self.assertTrue(pode_receber(self.ana, p['chave']), p['chave'])

    def test_desligar_cala_so_aquele_e_mail(self):
        pref = CalendarPreference.objects.create(user=self.ana, emails_desligados=['prazos'])
        self.ana.refresh_from_db()
        self.assertFalse(pode_receber(self.ana, 'prazos'))
        self.assertTrue(pode_receber(self.ana, 'pendencias'))
        self.assertEqual(pref.emails_desligados, ['prazos'])

    def test_sem_permissao_nao_recebe_e_nem_ve_o_botao(self):
        joao = _pessoa('joao@exemplo.com')          # sem permissão nenhuma
        self.assertFalse(pode_receber(joao, 'aniversarios'))
        caixa = {i['chave']: i for i in para_o_front(joao)}
        self.assertFalse(caixa['aniversarios']['visivel'])
        self.assertTrue(caixa['reserva']['visivel'])   # a reserva é dela, não precisa de permissão

    def test_ninguem_desliga_pela_porta_dos_fundos(self):
        """Salvar a tela não pode desligar o que a pessoa não pode ver, nem o
        que sai sempre, nem uma chave inventada."""
        joao = _pessoa('joao@exemplo.com')
        pref = CalendarPreference.objects.create(user=joao)
        joao.refresh_from_db()
        pref.refresh_from_db()
        saida = aplicar_mapa(pref, {'aniversarios': False, 'convite': False,
                                    'inventada': False, 'reserva': False}, user=joao)
        self.assertEqual(saida, ['reserva'])

    def test_superusuario_ve_tudo(self):
        chefe = User.objects.create_superuser(username='chefe', email='chefe@exemplo.com', password='x')
        for p in PREFERENCIAS:
            self.assertTrue(pode_receber(chefe, p['chave']), p['chave'])


class OFiltroNaHoraDoEnvioTest(TestCase):
    """O filtro está no `_send`, e não em quem chama — é o que garante que o
    caminho escrito amanhã obedeça sem saber que existe uma regra."""

    def setUp(self):
        self.ana = _pessoa('ana@exemplo.com', lists_view=True, reservas_view=True)
        CalendarPreference.objects.create(user=self.ana, emails_desligados=['reserva'])
        self.ana.refresh_from_db()

    def test_quem_desligou_sai_da_lista(self):
        self.assertEqual(filtrar_destinatarios(['ana@exemplo.com'], 'reservation'), [])
        self.assertEqual(filtrar_destinatarios(['ana@exemplo.com'], 'deadline'), ['ana@exemplo.com'])

    def test_quem_e_de_fora_passa(self):
        """O guia da viagem não tem conta nem tela de preferências — calá-lo
        seria puni-lo por não ser usuário."""
        self.assertEqual(filtrar_destinatarios(['guia@outracasa.com'], 'reservation'),
                         ['guia@outracasa.com'])

    def test_o_endereco_com_maiuscula_e_a_mesma_pessoa(self):
        self.assertEqual(filtrar_destinatarios(['Ana@Exemplo.com'], 'reservation'), [])

    def test_o_e_mail_nao_chega_a_ser_montado(self):
        from agenda import email_service
        ok = email_service.send_reservation_notice(
            'ana@exemplo.com', [{'name': 'Carlos', 'status': 'reservado'}],
            responsible_name='Ana', list_name='Itália')
        self.assertTrue(ok, 'ninguém querer não é falha de envio')
        self.assertFalse(EmailLog.objects.filter(email_type='reservation').exists())

    def test_convite_e_senha_passam_mesmo_desligados(self):
        """Eles são a chave da conta: não há como desligá-los, nem por engano."""
        pref = CalendarPreference.objects.get(user=self.ana)
        pref.emails_desligados = ['convite', 'redefinir-senha', 'reserva']
        pref.save()
        self.ana.refresh_from_db()
        self.assertEqual(filtrar_destinatarios(['ana@exemplo.com'], 'invite'), ['ana@exemplo.com'])
        self.assertEqual(filtrar_destinatarios(['ana@exemplo.com'], 'reset_password'), ['ana@exemplo.com'])

    def test_o_que_a_pessoa_pede_de_dedo_sai_mesmo_desligado(self):
        self.assertEqual(filtrar_destinatarios(['ana@exemplo.com'], 'reservation', a_pedido=True),
                         ['ana@exemplo.com'])


class ARotinaDiariaTest(TestCase):
    """O agendador passou a perguntar ao catálogo, e não a três colunas."""

    def setUp(self):
        self.ana = _pessoa('ana@exemplo.com', lists_view=True, passengers_view_full=True)
        self.joao = _pessoa('joao@exemplo.com')      # sem permissão de lista

    def _rodar(self, prazos=None, tarefas=None, aniversarios=None):
        from agenda import scheduler
        prazos = prazos or [{'passenger_name': 'Carlos', 'list_name': 'Itália'}]
        with patch.object(scheduler, '_collect_deadline_entries', return_value=(prazos, {})), \
             patch.object(scheduler, '_collect_task_entries', return_value=tarefas or []), \
             patch.object(scheduler, '_collect_birthday_entries', return_value=aniversarios or []), \
             patch('agenda.email_service.send_daily_digest', return_value=True) as enviar:
            scheduler._send_daily_notifications(date(2027, 4, 15), 23)
        return [c.args[0] for c in enviar.call_args_list]

    def test_quem_nunca_configurou_nada_recebe(self):
        self.assertIn('ana@exemplo.com', self._rodar())

    def test_quem_nao_pode_ver_lista_nao_recebe(self):
        self.assertNotIn('joao@exemplo.com', self._rodar())

    def test_quem_desligou_nao_recebe(self):
        CalendarPreference.objects.create(user=self.ana, emails_desligados=['prazos'])
        self.assertNotIn('ana@exemplo.com', self._rodar())

    def test_o_aniversario_so_vai_para_quem_pode_ver_a_ficha(self):
        from agenda import scheduler
        meio = _pessoa('meio@exemplo.com', lists_view=True)   # vê lista, não vê ficha completa
        with patch.object(scheduler, '_collect_deadline_entries', return_value=([], {})), \
             patch.object(scheduler, '_collect_task_entries', return_value=[]), \
             patch.object(scheduler, '_collect_birthday_entries',
                          return_value=[{'name': 'Carlos', 'birth_date': '14/09/1984'}]), \
             patch('agenda.email_service.send_daily_digest', return_value=True) as enviar:
            scheduler._send_daily_notifications(date(2027, 4, 15), 23)
        destinos = [c.args[0] for c in enviar.call_args_list]
        self.assertIn('ana@exemplo.com', destinos)
        self.assertNotIn(meio.email, destinos)
        self.assertNotIn('joao@exemplo.com', destinos)


class ATelaRecebeACaixaTest(TestCase):
    def setUp(self):
        self.ana = _pessoa('ana@exemplo.com', calendar_view=True)
        self.client.force_login(self.ana)

    def test_a_porta_devolve_a_caixa_inteira(self):
        r = self.client.get('/api/agenda/emails/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()['emails']), len(PREFERENCIAS))

    def test_as_preferencias_vem_com_o_estado_de_cada_e_mail(self):
        r = self.client.get('/api/agenda/preferences/')
        caixa = {i['chave']: i for i in r.json()['emails']}
        self.assertTrue(caixa['resumo-do-calendario']['ligado'])
        self.assertTrue(caixa['convite']['sempre'])

    def test_salvar_desliga_so_o_que_veio_marcado(self):
        r = self.client.patch('/api/agenda/preferences/',
                              {'email_prefs': {'resumo-do-calendario': False}},
                              content_type='application/json')
        self.assertEqual(r.status_code, 200)
        pref = CalendarPreference.objects.get(user=self.ana)
        self.assertEqual(pref.emails_desligados, ['resumo-do-calendario'])
        caixa = {i['chave']: i for i in r.json()['emails']}
        self.assertFalse(caixa['resumo-do-calendario']['ligado'])
