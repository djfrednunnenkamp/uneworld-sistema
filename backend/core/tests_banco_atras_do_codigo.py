"""QUANDO O BANCO FICA ATRÁS DO CÓDIGO, a tela tem de dizer o que fazer.

Em 28/09/2026 o botão "Gerar combo" devolveu uma pilha de execução de trinta
linhas dentro de um aviso vermelho: `no such column:
drive_drivepubliclink.senha_hash`. O servidor de desenvolvimento tinha
recarregado o código sozinho (alguém mexeu num arquivo) e o banco continuou
onde estava — o `start.sh`, que aplica as migrações pendentes, tinha rodado
horas antes.

O aviso existia, no terminal. Este middleware o leva para onde o problema
aparece. E, principalmente, ele SÓ AFIRMA O QUE PODE PROVAR: sem migração
pendente, um erro de esquema de verdade continua subindo inteiro.
"""
from unittest.mock import patch

from django.db import OperationalError, ProgrammingError
from django.test import RequestFactory, TestCase, override_settings

from core.middleware import BancoAtrasDoCodigoMiddleware


class _Migracao:
    def __init__(self, app_label):
        self.app_label = app_label


def _meio():
    return BancoAtrasDoCodigoMiddleware(lambda r: None)


def _pedido():
    return RequestFactory().post('/api/vouchers/20/combo/')


O_ERRO_REAL = OperationalError('no such column: drive_drivepubliclink.senha_hash')


@override_settings(DEBUG=True)
class BancoAtrasDoCodigoTest(TestCase):

    def test_com_migracao_pendente_diz_o_que_fazer(self):
        with patch('core.middleware._migracoes_que_faltam',
                   return_value=[_Migracao('drive'), _Migracao('drive'), _Migracao('passengers')]):
            r = _meio().process_exception(_pedido(), O_ERRO_REAL)
        self.assertEqual(r.status_code, 500)
        texto = r.content.decode()
        self.assertIn('manage.py migrate', texto)
        self.assertIn('3 migra', texto, 'diz QUANTAS faltam')
        self.assertIn('drive', texto)
        self.assertIn('passengers', texto, 'e em quais apps')

    def test_SEM_migracao_pendente_o_erro_original_sobe(self):
        """Um defeito de esquema de verdade (coluna que o código escreveu
        errado) não pode ser disfarçado de "rode o migrate" — é o erro
        original que permite consertá-lo."""
        with patch('core.middleware._migracoes_que_faltam', return_value=[]):
            self.assertIsNone(_meio().process_exception(_pedido(), O_ERRO_REAL))

    def test_o_Postgres_fala_diferente_e_tambem_e_entendido(self):
        erro = ProgrammingError('column drive_drivepubliclink.senha_hash does not exist')
        with patch('core.middleware._migracoes_que_faltam', return_value=[_Migracao('drive')]):
            self.assertEqual(_meio().process_exception(_pedido(), erro).status_code, 500)

    def test_erro_de_banco_que_NAO_e_de_esquema_passa_reto(self):
        erro = OperationalError('database is locked')
        with patch('core.middleware._migracoes_que_faltam', return_value=[_Migracao('drive')]):
            self.assertIsNone(_meio().process_exception(_pedido(), erro))

    def test_erro_que_nem_e_de_banco_passa_reto(self):
        with patch('core.middleware._migracoes_que_faltam', return_value=[_Migracao('drive')]):
            self.assertIsNone(_meio().process_exception(_pedido(), ValueError('outra coisa')))

    @override_settings(DEBUG=False)
    def test_em_PRODUCAO_o_middleware_nao_opina(self):
        """Lá o `entrypoint.sh` aplica as migrações antes da primeira
        requisição; mandar alguém "rodar o migrate" seria conselho errado."""
        with patch('core.middleware._migracoes_que_faltam', return_value=[_Migracao('drive')]):
            self.assertIsNone(_meio().process_exception(_pedido(), O_ERRO_REAL))

    def test_descobrir_o_motivo_nunca_vira_um_SEGUNDO_erro(self):
        """Se a própria consulta de migrações pendentes falhar (banco fora do
        ar), o middleware se cala em vez de estourar por cima do erro real."""
        from core.middleware import _migracoes_que_faltam
        with patch('django.db.migrations.executor.MigrationExecutor',
                   side_effect=Exception('banco fora do ar')):
            self.assertEqual(_migracoes_que_faltam(), [])

    def test_no_banco_DE_VERDADE_nao_ha_nada_pendente(self):
        """O teste roda contra um banco recém-migrado: se algo aparecer aqui,
        falta uma migração no repositório (modelo mexido sem `makemigrations`)."""
        from core.middleware import _migracoes_que_faltam
        self.assertEqual(_migracoes_que_faltam(), [])

    def test_ELE_RECONHECE_de_verdade_um_banco_atrasado(self):
        """O teste que faltava — e que teria evitado um defeito bobo.

        Os testes acima substituem `_migracoes_que_faltam`, então passavam
        mesmo com ela devolvendo sempre lista vazia (era o que acontecia: um
        `AttributeError` caía no `except` e ninguém via). Aqui a função roda de
        verdade, contra um banco de propósito atrasado: apagar o registro de
        uma migração do `django_migrations` é exatamente o estado de quem fez
        `git pull` e não rodou o migrate. O `TestCase` desfaz isso ao sair.
        """
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        from core.middleware import _migracoes_que_faltam

        registro = MigrationRecorder(connection)
        ultima = registro.migration_qs.filter(app='drive').order_by('id').last()
        self.assertIsNotNone(ultima, 'o app drive precisa ter migração aplicada aqui')
        registro.migration_qs.filter(pk=ultima.pk).delete()

        faltam = _migracoes_que_faltam()
        self.assertTrue(faltam, 'com uma migração faltando, a lista NÃO pode vir vazia')
        self.assertIn('drive', {m.app_label for m in faltam})
        self.assertIn(ultima.name, {m.name for m in faltam})
