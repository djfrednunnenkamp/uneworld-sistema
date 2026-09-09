"""O que roda em segundo plano também tem dono.

Exclusão em massa, importação de planilha e carga de cidades rodam numa THREAD,
fora da requisição — e a thread não herda o usuário que a disparou. O log dessas
ações saía todo assinado como "Sistema": justamente as ações que mais precisam
de responsável (apagar 400 passageiros de uma vez) eram as que não diziam de
quem foram.
"""
import threading
import time

from django.contrib.auth.models import User
from django.test import TransactionTestCase

from audit.middleware import usar_contexto, contexto_atual
from audit.models import AuditLog
from dashboard.jobs import run_job


class ContextoDeAuditoriaTest(TransactionTestCase):
    def test_o_contexto_volta_ao_que_era_ao_sair(self):
        """A thread é reaproveitada: deixar o usuário pendurado atribuiria a
        próxima ação a quem já foi embora."""
        with usar_contexto('alguem', '10.0.0.1', 'csv'):
            self.assertEqual(contexto_atual(), ('alguem', '10.0.0.1', 'csv'))
        self.assertEqual(contexto_atual(), (None, None, None))

    def test_uma_thread_nao_ve_o_usuario_da_outra(self):
        visto = {}

        def outra():
            visto['thread'] = contexto_atual()

        with usar_contexto('ana', '10.0.0.1', None):
            t = threading.Thread(target=outra)
            t.start(); t.join()
        self.assertEqual(visto['thread'], (None, None, None))


class JobAssinadoTest(TransactionTestCase):
    """`run_job` leva o autor da requisição para dentro da thread."""

    def test_o_que_o_job_grava_fica_no_nome_de_quem_disparou(self):
        from config_api.models import ConfigJobRole
        ana = User.objects.create_user('ana2', 'ana2@x.com', 'Sx7!kdue92Lm',
                                       first_name='Ana', last_name='Souza')
        AuditLog.objects.all().delete()
        pronto = threading.Event()

        def tarefa(progress):
            ConfigJobRole.objects.create(name='Cargo criado pelo job')
            pronto.set()
            return {}

        with usar_contexto(ana, '10.0.0.7', None):
            run_job('teste', 'Teste', tarefa, scope='config')
        self.assertTrue(pronto.wait(timeout=10), 'o job não rodou')
        for _ in range(50):   # o log é gravado logo depois do create
            log = AuditLog.objects.filter(model_name='ConfigJobRole', action='create').first()
            if log:
                break
            time.sleep(0.1)
        self.assertIsNotNone(log, 'o job gravou sem deixar log')
        self.assertEqual(log.user_display, 'Ana Souza')
        self.assertEqual(log.user_id, ana.pk)
        self.assertEqual(log.ip_address, '10.0.0.7')


class ExclusaoEmMassaTest(TransactionTestCase):
    """A ação em massa da lixeira grava linha a linha — e cada linha vai para o
    log com a ação certa (apagado/restaurado), não como "atualizado"."""

    def test_apagar_e_restaurar_em_massa_deixam_rastro_de_cada_registro(self):
        from passengers.models import Passenger
        ana = User.objects.create_user('ana3', 'ana3@x.com', 'Sx7!kdue92Lm', first_name='Ana')
        p1 = Passenger.objects.create(full_name='Passageiro Um')
        p2 = Passenger.objects.create(full_name='Passageiro Dois')
        AuditLog.objects.all().delete()

        with usar_contexto(ana, '10.0.0.9', None):
            for p in (p1, p2):
                p.is_deleted = True
                p.save(update_fields=['is_deleted'])

        for p in (p1, p2):
            log = AuditLog.objects.filter(model_name='Passenger', object_id=str(p.pk)).first()
            self.assertIsNotNone(log, f'{p} sumiu sem log')
            self.assertEqual(log.action, 'delete', 'mandar para a lixeira tem que ser "apagado", não "atualizado"')
            self.assertEqual(log.user_display, 'Ana')

        AuditLog.objects.all().delete()
        with usar_contexto(ana, '10.0.0.9', None):
            p1.is_deleted = False
            p1.save(update_fields=['is_deleted'])
        log = AuditLog.objects.filter(model_name='Passenger', object_id=str(p1.pk)).first()
        self.assertEqual(log.action, 'restore')
