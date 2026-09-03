"""O aviso de mudança leva o id de quem mudou — e só sai depois do commit.

Sem o id, a tela baixava a lista inteira a cada aviso (2.100 usuários, 1,5 MB —
até para avisar que alguém fez login). Saindo antes do commit, quem recarregava
lia o banco no estado anterior e a tela ficava um evento atrás.
"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from django.db import transaction

from dashboard import signals


# TransactionTestCase (e não TestCase): o aviso sai no COMMIT, e o TestCase
# envolve cada teste numa transação que nunca fecha — nada sairia, e o teste
# passaria a medir o próprio andaime em vez do comportamento.
class AvisoComIdTest(TransactionTestCase):
    def test_o_aviso_de_usuario_leva_o_id(self):
        with patch.object(signals, '_enviar') as enviar:
            u = User.objects.create_user('zz', 'zz@x.com', 'Sx7!kdue92Lm')
        chamadas = [c.args for c in enviar.call_args_list]
        self.assertIn(('users', u.pk), chamadas)

    def test_permissao_avisa_com_o_id_do_USUARIO(self):
        u = User.objects.create_user('zz2', 'zz2@x.com', 'Sx7!kdue92Lm')
        from users_api.permissions import get_user_permissions
        perms = get_user_permissions(u)
        with patch.object(signals, '_enviar') as enviar:
            perms.agencies_view = True
            perms.save()
        # O id que a tela conhece é o do usuário, não o da linha de permissões.
        self.assertIn(('users', u.pk), [c.args for c in enviar.call_args_list])


class AvisoDepoisDoCommitTest(TransactionTestCase):
    def test_nada_sai_enquanto_a_transacao_esta_aberta(self):
        with patch.object(signals, '_enviar') as enviar:
            with transaction.atomic():
                User.objects.create_user('zz3', 'zz3@x.com', 'Sx7!kdue92Lm')
                self.assertEqual(enviar.call_count, 0, 'avisou antes de fechar a transação')
            self.assertGreater(enviar.call_count, 0, 'não avisou depois do commit')

    def test_transacao_desfeita_nao_avisa_ninguem(self):
        with patch.object(signals, '_enviar') as enviar:
            try:
                with transaction.atomic():
                    User.objects.create_user('zz4', 'zz4@x.com', 'Sx7!kdue92Lm')
                    raise RuntimeError('desfaz')
            except RuntimeError:
                pass
            self.assertEqual(enviar.call_count, 0)
