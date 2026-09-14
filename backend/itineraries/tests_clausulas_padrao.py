"""A CLÁUSULA PADRÃO VALE EM TODO ROTEIRO — e tirar exige permissão.

A cláusula da estrelinha é a regra da casa. Antes, ela só entrava nos roteiros
criados DEPOIS de virar padrão: quem tinha cem roteiros no ar precisava abrir os
cem e marcá-la à mão, e um esquecido é um contrato assinado sem a regra.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from config_api.models import ContractClause
from itineraries.models import Itinerary
from itineraries.clausulasPadrao import (clausulas_do_roteiro, ids_padrao,
                                          pode_tirar_padrao, sanear_remocoes)
from users_api.models import UserPermissions


class RegraDaPadraoTests(TestCase):
    def setUp(self):
        self.padrao = ContractClause.objects.create(name='ZZ Padrão', content='x', is_default=True)
        self.avulsa = ContractClause.objects.create(name='ZZ Avulsa', content='y')
        self.it = Itinerary.objects.create(name='ZZ Regras')

    def test_a_padrao_conta_mesmo_sem_ninguem_marcar(self):
        """Inclusive num roteiro que já existia antes de ela virar padrão."""
        self.assertEqual(clausulas_do_roteiro(self.it), {self.padrao.id})

    def test_a_marcada_a_mao_entra_junto(self):
        self.it.clauses.add(self.avulsa)
        self.assertEqual(clausulas_do_roteiro(self.it), {self.padrao.id, self.avulsa.id})

    def test_a_padrao_TIRADA_deste_roteiro_nao_entra(self):
        self.it.clauses_removed = [self.padrao.id]
        self.it.save(update_fields=['clauses_removed'])
        self.assertEqual(clausulas_do_roteiro(self.it), set())

    def test_tirar_uma_nao_tira_a_outra(self):
        outra = ContractClause.objects.create(name='ZZ Padrão 2', content='z', is_default=True)
        self.it.clauses_removed = [self.padrao.id]
        self.it.save(update_fields=['clauses_removed'])
        self.assertEqual(clausulas_do_roteiro(self.it), {outra.id})

    def test_deixar_de_ser_padrao_tira_de_todos(self):
        self.padrao.is_default = False
        self.padrao.save(update_fields=['is_default'])
        self.assertEqual(ids_padrao(), set())
        self.assertEqual(clausulas_do_roteiro(self.it), set())


class PermissaoDeTirarTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.chefe = User.objects.create_superuser('chefe', 'c@x.com', 'x')
        self.comum = User.objects.create_user('comum', 'u@x.com', 'x')
        self.autorizado = User.objects.create_user('aut', 'a@x.com', 'x')
        UserPermissions.objects.create(user=self.autorizado, roteiros_clausulas_padrao=True)

    def test_quem_pode_tirar(self):
        self.assertTrue(pode_tirar_padrao(self.chefe))
        self.assertTrue(pode_tirar_padrao(self.autorizado))
        self.assertFalse(pode_tirar_padrao(self.comum))

    def test_sem_permissao_a_retirada_e_ignorada(self):
        self.assertEqual(sanear_remocoes([7], [], self.comum), [])
        self.assertEqual(sanear_remocoes([7], [], self.autorizado), [7])

    def test_DEVOLVER_uma_clausula_nao_precisa_de_permissao(self):
        """Voltar a seguir a regra da casa é sempre permitido — só sair dela é
        que é decisão."""
        self.assertEqual(sanear_remocoes([], [7], self.comum), [])
        self.assertEqual(sanear_remocoes([7], [7, 9], self.comum), [7], 'devolveu a 9, manteve a 7')


class ApiDaRetiradaTests(TestCase):
    """A trava tem de estar no SERVIDOR: a da tela é conveniência."""

    def setUp(self):
        User = get_user_model()
        self.padrao = ContractClause.objects.create(name='ZZ Padrão API', content='x', is_default=True)
        self.it = Itinerary.objects.create(name='ZZ Regras API')
        self.comum = User.objects.create_user('semperm', 's@x.com', 'x', is_staff=True)
        UserPermissions.objects.create(user=self.comum, roteiros_view=True, roteiros_open=True, roteiros_edit=True)
        self.aut = User.objects.create_user('comperm', 'p@x.com', 'x', is_staff=True)
        UserPermissions.objects.create(user=self.aut, roteiros_view=True, roteiros_open=True, roteiros_edit=True,
                                       roteiros_publish=True, roteiros_clausulas_padrao=True)

    def _patch(self, user, dados):
        self.client.force_login(user)
        return self.client.patch(f'/api/itineraries/{self.it.id}/', data=dados, content_type='application/json')

    def test_sem_permissao_o_servidor_RECUSA_a_retirada(self):
        r = self._patch(self.comum, {'clauses_removed': [self.padrao.id]})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.it.refresh_from_db()
        self.assertEqual(self.it.clauses_removed, [], 'a cláusula padrão continua valendo')

    def test_com_permissao_a_retirada_vale(self):
        r = self._patch(self.aut, {'clauses_removed': [self.padrao.id]})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.it.refresh_from_db()
        self.assertEqual(self.it.clauses_removed, [self.padrao.id])

    def test_a_outra_porta_tambem_e_travada(self):
        """Desmarcar pela lista de marcadas dá no mesmo — e passa pela mesma trava."""
        self.it.clauses.add(self.padrao)
        r = self._patch(self.comum, {'clauses': []})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.it.refresh_from_db()
        self.assertIn(self.padrao.id, list(self.it.clauses.values_list('id', flat=True)))

    def test_com_permissao_a_outra_porta_funciona(self):
        self.it.clauses.add(self.padrao)
        r = self._patch(self.aut, {'clauses': []})
        self.assertEqual(r.status_code, 200, r.content[:300])
        self.it.refresh_from_db()
        self.assertEqual(list(self.it.clauses.values_list('id', flat=True)), [])

    def test_a_foto_publicada_leva_as_clausulas_QUE_VALEM(self):
        """O contrato lê `clauses_effective`: a padrão entra sem estar marcada, e
        a que este roteiro tirou não entra — mesmo estando na lista de marcadas
        por algum caminho antigo."""
        self.client.force_login(self.aut)
        r = self.client.post(f'/api/itineraries/{self.it.id}/publish/')
        self.assertEqual(r.status_code, 200, r.content[:300])
        pub = self.client.get(f'/api/itineraries/{self.it.id}/public/').json()
        self.assertIn(self.padrao.id, pub['clauses_effective'],
                      'a cláusula da estrelinha tem de chegar ao contrato sozinha')
        self.assertNotIn(self.padrao.id, pub['clauses'],
                         'ela vale sem estar marcada: o roteiro guarda a exceção, não a marcação')
        self._patch(self.aut, {'clauses_removed': [self.padrao.id]})
        self.client.post(f'/api/itineraries/{self.it.id}/publish/')
        pub2 = self.client.get(f'/api/itineraries/{self.it.id}/public/').json()
        self.assertNotIn(self.padrao.id, pub2['clauses_effective'])
