"""A marca de "este documento está sendo feito".

A coluna do documento mostrava dois estados — tem e não tem —, e o "não tem"
vinha igual para quem ninguém procurou ainda e para quem já prometeu entregar
no dia 20. Estes testes guardam as três coisas que fazem a diferença valer:

  1. a marca é da PESSOA, então aparece em todas as listas dela;
  2. ela morre sozinha quando o documento chega (senão a lista mentiria
     justamente depois de o problema ser resolvido);
  3. passado o prazo, o aviso sai no e-mail diário — para quem pode vê-lo.
"""
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from agenda.models import CalendarPreference
from passengers.models import DocumentInProgress, Passenger, PassengerDocument
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions

HOJE = date(2027, 4, 15)


def _pessoa(nome='Carlos Pereira', **extra):
    return Passenger.objects.create(full_name=nome, **extra)


def _usuario(username, **perms):
    u = User.objects.create_user(username=username, email=f'{username}@exemplo.com', password='x')
    UserPermissions.objects.update_or_create(user=u, defaults=perms)
    return User.objects.select_related('permissions').get(pk=u.pk)


def _lista(nome='Itália Clássica', **extra):
    return PassengerList.objects.create(name=nome, **extra)


class AMarcaEhDaPessoaTest(APITestCase):
    def setUp(self):
        self.ana = _usuario('ana', passengers_edit=True, lists_view=True)
        self.client.force_authenticate(self.ana)
        self.carlos = _pessoa()

    def test_criar_pela_porta(self):
        r = self.client.post('/api/passengers/em-andamento/', {
            'passenger': self.carlos.id, 'doc_type': 'passport',
            'deadline': str(timezone.localdate() + timedelta(days=10)),
            'notes': 'protocolo na PF',
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(DocumentInProgress.objects.count(), 1)
        self.assertEqual(DocumentInProgress.objects.get().created_by, self.ana)
        self.assertFalse(r.data['atrasado'])

    def test_prazo_no_passado_nao_entra(self):
        r = self.client.post('/api/passengers/em-andamento/', {
            'passenger': self.carlos.id, 'doc_type': 'passport',
            'deadline': str(timezone.localdate() - timedelta(days=1)),
        }, format='json')
        self.assertEqual(r.status_code, 400)

    def test_uma_aberta_por_documento(self):
        """Duas marcas ABERTAS do mesmo documento seriam dois prazos para o
        mesmo fato — e a coluna teria de escolher um. Depois de resolvida, pode
        haver outra: quem já refez o passaporte uma vez pode refazê-lo de novo."""
        dados = {'passenger': self.carlos.id, 'doc_type': 'passport',
                 'deadline': str(timezone.localdate() + timedelta(days=10))}
        r1 = self.client.post('/api/passengers/em-andamento/', dados, format='json')
        self.assertEqual(r1.status_code, 201, r1.data)
        r2 = self.client.post('/api/passengers/em-andamento/', dados, format='json')
        self.assertEqual(r2.status_code, 400)
        # A frase tem de servir para quem lê na tela, e não falar de "set único".
        self.assertIn('já está marcada', str(r2.data))

        self.client.post(f"/api/passengers/em-andamento/{r1.data['id']}/baixar/")
        r3 = self.client.post('/api/passengers/em-andamento/', dados, format='json')
        self.assertEqual(r3.status_code, 201, r3.data)

    def test_a_listagem_traz_so_as_abertas(self):
        aberta = DocumentInProgress.objects.create(
            passenger=self.carlos, doc_type='passport', deadline=timezone.localdate())
        DocumentInProgress.objects.create(
            passenger=self.carlos, doc_type='rg', deadline=timezone.localdate(),
            resolved_at=timezone.now())
        r = self.client.get(f'/api/passengers/em-andamento/?passenger={self.carlos.id}')
        self.assertEqual([i['id'] for i in r.data], [aberta.id])
        r = self.client.get(f'/api/passengers/em-andamento/?passenger={self.carlos.id}&todas=1')
        self.assertEqual(len(r.data), 2)

    def test_baixa_na_mao_guarda_quem_deu(self):
        m = DocumentInProgress.objects.create(
            passenger=self.carlos, doc_type='passport', deadline=timezone.localdate())
        r = self.client.post(f'/api/passengers/em-andamento/{m.id}/baixar/')
        self.assertEqual(r.status_code, 200)
        m.refresh_from_db()
        self.assertIsNotNone(m.resolved_at)
        self.assertEqual(m.resolved_by, self.ana)

    def test_quem_nao_edita_passageiro_nao_marca(self):
        joao = _usuario('joao', lists_view=True)
        self.client.force_authenticate(joao)
        r = self.client.post('/api/passengers/em-andamento/', {
            'passenger': self.carlos.id, 'doc_type': 'passport',
            'deadline': str(timezone.localdate() + timedelta(days=5)),
        }, format='json')
        self.assertEqual(r.status_code, 403)


class OAtrasoTest(APITestCase):
    def test_o_dia_do_prazo_ainda_nao_e_atraso(self):
        """Quem prometeu "até dia 20" tem o dia 20 inteiro."""
        c = _pessoa()
        m = DocumentInProgress.objects.create(passenger=c, doc_type='passport', deadline=HOJE)
        self.assertEqual(m.dias_de_atraso(HOJE), 0)
        self.assertFalse(m.atrasado(HOJE))
        self.assertEqual(m.dias_de_atraso(HOJE + timedelta(days=1)), 1)
        self.assertTrue(m.atrasado(HOJE + timedelta(days=1)))

    def test_marca_resolvida_nunca_esta_atrasada(self):
        c = _pessoa()
        m = DocumentInProgress.objects.create(passenger=c, doc_type='passport',
                                              deadline=HOJE - timedelta(days=30),
                                              resolved_at=timezone.now())
        self.assertEqual(m.dias_de_atraso(HOJE), 0)


class ABaixaAutomaticaTest(APITestCase):
    """Chegou o documento, a marca cai — senão a lista cobraria o que já chegou."""

    def setUp(self):
        self.carlos = _pessoa()

    def _documento(self, doc_type, **extra):
        return PassengerDocument.objects.create(
            passenger=self.carlos, doc_type=doc_type, file='docs/exemplo.pdf', **extra)

    def test_passaporte_novo_fecha_a_marca(self):
        m = DocumentInProgress.objects.create(passenger=self.carlos, doc_type='passport',
                                              deadline=timezone.localdate())
        doc = self._documento('passport')
        m.refresh_from_db()
        self.assertIsNotNone(m.resolved_at)
        self.assertEqual(m.resolved_document, doc)
        # Caiu sozinha: sem gente no `resolved_by` é como o histórico sabe disso.
        self.assertIsNone(m.resolved_by)

    def test_documento_de_outro_tipo_nao_fecha(self):
        m = DocumentInProgress.objects.create(passenger=self.carlos, doc_type='passport',
                                              deadline=timezone.localdate())
        self._documento('rg')
        m.refresh_from_db()
        self.assertIsNone(m.resolved_at)

    def test_o_visto_do_pais_certo_fecha_e_o_de_outro_nao(self):
        m = DocumentInProgress.objects.create(passenger=self.carlos, doc_type='visa',
                                              country='Estados Unidos',
                                              deadline=timezone.localdate())
        self._documento('visa', issued_by='Japão')
        m.refresh_from_db()
        self.assertIsNone(m.resolved_at, 'visto de outro país não resolve nada')

        self._documento('visa', issued_by='estados unidos')   # sem acento e em caixa baixa
        m.refresh_from_db()
        self.assertIsNotNone(m.resolved_at)

    def test_editar_documento_antigo_nao_da_baixa(self):
        doc = self._documento('passport')
        m = DocumentInProgress.objects.create(passenger=self.carlos, doc_type='passport',
                                              deadline=timezone.localdate())
        doc.doc_number = '123'
        doc.save()
        m.refresh_from_db()
        self.assertIsNone(m.resolved_at)


class OAvisoDiarioTest(APITestCase):
    """O atraso entra no e-mail que já sai de manhã — e só para quem pode vê-lo."""

    def setUp(self):
        self.carlos = _pessoa()
        self.lista = _lista(end_date=HOJE + timedelta(days=60))
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.carlos)
        self.marca = DocumentInProgress.objects.create(
            passenger=self.carlos, doc_type='passport', deadline=HOJE - timedelta(days=3))

    def _coletar(self):
        from agenda.scheduler import _collect_documentos_atrasados
        return _collect_documentos_atrasados(HOJE)

    def test_o_que_o_e_mail_diz(self):
        entries, _ = self._coletar()
        self.assertEqual(len(entries), 1)
        e = entries[0]
        # O nome vem como está no cadastro — a casa guarda em maiúsculas.
        self.assertEqual(e['passenger_name'], 'CARLOS PEREIRA')
        self.assertEqual(e['list_name'], 'Itália Clássica')
        self.assertEqual(e['documento'], 'Passaporte')
        self.assertEqual(e['dias'], 3)

    def test_dentro_do_prazo_nao_vira_aviso(self):
        self.marca.deadline = HOJE + timedelta(days=2)
        self.marca.save()
        self.assertEqual(self._coletar()[0], [])

    def test_viagem_que_ja_passou_nao_cobra_documento(self):
        self.lista.end_date = HOJE - timedelta(days=1)
        self.lista.save()
        self.assertEqual(self._coletar()[0], [])

    def test_uma_linha_por_lista_viva(self):
        """Quem está em duas listas gera dois avisos — são equipes diferentes."""
        outra = _lista('Natal em Gramado', end_date=HOJE + timedelta(days=200))
        ListEnrollment.objects.create(passenger_list=outra, passenger=self.carlos)
        entries, _ = self._coletar()
        self.assertEqual(sorted(e['list_name'] for e in entries),
                         ['Itália Clássica', 'Natal em Gramado'])

    def test_quem_desligou_o_aviso_nao_recebe(self):
        from agenda import scheduler
        ana = _usuario('ana', lists_view=True)
        CalendarPreference.objects.create(user=ana, emails_desligados=['documentos-em-atraso'])
        sem_perm = _usuario('joao')

        with patch.object(scheduler, '_collect_deadline_entries', return_value=([], {})), \
             patch.object(scheduler, '_collect_task_entries', return_value=[]), \
             patch.object(scheduler, '_collect_birthday_entries', return_value=[]), \
             patch('agenda.email_service.send_daily_digest', return_value=True) as enviar:
            scheduler._send_daily_notifications(HOJE, 23)
        destinos = [c.args[0] for c in enviar.call_args_list]
        self.assertNotIn(ana.email, destinos)
        self.assertNotIn(sem_perm.email, destinos)

    def test_quem_pode_ver_lista_recebe(self):
        from agenda import scheduler
        maria = _usuario('maria', lists_view=True)
        with patch.object(scheduler, '_collect_deadline_entries', return_value=([], {})), \
             patch.object(scheduler, '_collect_task_entries', return_value=[]), \
             patch.object(scheduler, '_collect_birthday_entries', return_value=[]), \
             patch('agenda.email_service.send_daily_digest', return_value=True) as enviar:
            scheduler._send_daily_notifications(HOJE, 23)
        chamada = [c for c in enviar.call_args_list if c.args[0] == maria.email]
        self.assertTrue(chamada, 'quem pode ver lista deveria receber o aviso')
        # O 7º argumento é a lista de documentos atrasados.
        self.assertEqual(len(chamada[0].args[6]), 1)
