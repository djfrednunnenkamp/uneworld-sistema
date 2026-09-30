"""A AGÊNCIA MANDA NO ACESSO DE QUEM É DELA.

Pedido do Fred (29/09/2026): *"se a agência está indisponível, os usuários dela
têm que ser bloqueados, não podem mais acessar o sistema; e se a agência é
deletada, o usuário dela também vai ser deletado. Cria essa regra no banco, que
seja cumprida"*.

Decisões dele, perguntadas na hora:
  · só agência **ATIVA** abre a porta (pendente, inativa e rascunho bloqueiam);
  · quando a agência volta, voltam **só os que ela derrubou** — quem foi
    bloqueado individualmente continua bloqueado.

A regra mora num sinal do modelo, e é isso que estes testes cobram: eles mexem
na agência DIRETO (nada de API), que é o jeito de provar que a regra vale em
qualquer caminho — importação de planilha, admin, `shell`.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency, AgencyMember
from users_api.models import UserPermissions


def criar_usuario(login, **campos):
    u = User.objects.create_user(login, f'{login}@x.com', 'Senha!2345', **campos)
    UserPermissions.objects.get_or_create(user=u)
    return u


class AgenciaMandaNoAcessoTest(TestCase):
    def setUp(self):
        self.agencia = Agency.objects.create(name='Deparis Turismo', status='active')
        self.pessoa = criar_usuario('ana.ag')
        AgencyMember.objects.create(agency=self.agencia, user=self.pessoa)

    def _recarregar(self):
        self.pessoa.refresh_from_db()
        return self.pessoa, UserPermissions.objects.get(user=self.pessoa)

    # ── bloquear ────────────────────────────────────────────────────────────
    def test_agencia_inativa_bloqueia_quem_e_dela(self):
        self.agencia.status = 'inactive'
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertFalse(pessoa.is_active, 'não pode mais acessar o sistema')
        self.assertTrue(perms.bloqueio_da_agencia)
        self.assertFalse(perms.is_deleted, 'bloquear não é excluir')

    def test_pendente_e_rascunho_tambem_bloqueiam(self):
        """Decisão do Fred: só ATIVA abre a porta. Pendente é cadastro que ainda
        não foi aprovado; rascunho é cadastro pela metade."""
        for situacao in ('pending', 'rascunho'):
            self.agencia.status = situacao
            self.agencia.save()
            pessoa, _ = self._recarregar()
            self.assertFalse(pessoa.is_active, f'status {situacao} deveria bloquear')
            self.agencia.status = 'active'
            self.agencia.save()

    # ── excluir ─────────────────────────────────────────────────────────────
    def test_agencia_excluida_exclui_quem_e_dela(self):
        self.agencia.is_deleted = True
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertFalse(pessoa.is_active)
        self.assertTrue(perms.is_deleted, 'o usuário vai junto para a lixeira')
        self.assertIsNotNone(perms.deleted_at)
        self.assertTrue(perms.exclusao_da_agencia)

    # ── voltar ──────────────────────────────────────────────────────────────
    def test_agencia_reativada_traz_de_volta_quem_ela_derrubou(self):
        self.agencia.status = 'inactive'
        self.agencia.save()
        self.agencia.status = 'active'
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertTrue(pessoa.is_active)
        self.assertFalse(perms.bloqueio_da_agencia)
        self.assertFalse(perms.exclusao_da_agencia)

    def test_agencia_restaurada_da_lixeira_traz_o_usuario_junto(self):
        self.agencia.is_deleted = True
        self.agencia.save()
        self.agencia.is_deleted = False
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertTrue(pessoa.is_active)
        self.assertFalse(perms.is_deleted)
        self.assertFalse(perms.bloqueio_da_agencia)
        self.assertFalse(perms.exclusao_da_agencia)

    def test_restaurada_MAS_inativa_volta_a_existir_bloqueado(self):
        """Sair da lixeira não é voltar ao ar: a agência restaurada continua
        fora até alguém reativá-la, e o acesso acompanha."""
        self.agencia.status = 'inactive'
        self.agencia.is_deleted = True
        self.agencia.save()
        self.agencia.is_deleted = False
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertFalse(perms.is_deleted, 'saiu da lixeira')
        self.assertFalse(pessoa.is_active, 'mas continua sem entrar')
        self.assertTrue(perms.bloqueio_da_agencia)

    def test_quem_foi_bloqueado_A_MAO_nao_volta_de_carona(self):
        """A decisão que você tomou sobre UMA PESSOA não é desfeita por reativar
        a agência — foi a razão de guardar quem derrubou cada acesso."""
        self.pessoa.is_active = False
        self.pessoa.save(update_fields=['is_active'])
        self.agencia.status = 'inactive'
        self.agencia.save()
        self.agencia.status = 'active'
        self.agencia.save()
        pessoa, perms = self._recarregar()
        self.assertFalse(pessoa.is_active, 'continua bloqueado, como você deixou')
        self.assertFalse(perms.bloqueio_da_agencia)
        self.assertFalse(perms.exclusao_da_agencia)

    def test_quem_foi_excluido_A_MAO_nao_volta_de_carona(self):
        perms = UserPermissions.objects.get(user=self.pessoa)
        perms.is_deleted = True
        perms.save(update_fields=['is_deleted'])
        self.agencia.status = 'inactive'
        self.agencia.save()
        self.agencia.status = 'active'
        self.agencia.save()
        _, perms = self._recarregar()
        self.assertTrue(perms.is_deleted, 'excluído à mão continua excluído')

    # ── quem NÃO é governado pela agência ───────────────────────────────────
    def test_gente_da_casa_com_vinculo_nao_e_bloqueada(self):
        """Quem administra a agência de dentro da operadora é staff e tem
        vínculo — a mesma definição de equipe interna do resto do sistema."""
        chefe = criar_usuario('chefe', is_staff=True)
        AgencyMember.objects.create(agency=self.agencia, user=chefe)
        self.agencia.status = 'inactive'
        self.agencia.save()
        chefe.refresh_from_db()
        self.assertTrue(chefe.is_active)

    def test_quem_atende_por_DUAS_agencias_so_cai_quando_as_duas_caem(self):
        outra = Agency.objects.create(name='Segunda Agência', status='active')
        AgencyMember.objects.create(agency=outra, user=self.pessoa)
        self.agencia.status = 'inactive'
        self.agencia.save()
        pessoa, _ = self._recarregar()
        self.assertTrue(pessoa.is_active, 'ainda tem uma casa de pé')
        outra.status = 'inactive'
        outra.save()
        pessoa, _ = self._recarregar()
        self.assertFalse(pessoa.is_active)

    def test_usuario_sem_agencia_nenhuma_nao_e_tocado(self):
        solto = criar_usuario('solto')
        self.agencia.status = 'inactive'
        self.agencia.save()
        solto.refresh_from_db()
        self.assertTrue(solto.is_active)

    # ── entrar e sair da agência ────────────────────────────────────────────
    def test_conta_nova_em_agencia_fora_do_ar_JA_NASCE_bloqueada(self):
        self.agencia.status = 'inactive'
        self.agencia.save()
        nova = criar_usuario('nova')
        AgencyMember.objects.create(agency=self.agencia, user=nova)
        nova.refresh_from_db()
        self.assertFalse(nova.is_active, 'senão haveria uma janela para entrar')

    def test_desvinculado_da_agencia_fora_do_ar_volta_a_entrar(self):
        self.agencia.status = 'inactive'
        self.agencia.save()
        AgencyMember.objects.filter(agency=self.agencia, user=self.pessoa).delete()
        pessoa, perms = self._recarregar()
        self.assertTrue(pessoa.is_active)
        self.assertFalse(perms.bloqueio_da_agencia)
        self.assertFalse(perms.exclusao_da_agencia)

    # ── a porta do login ────────────────────────────────────────────────────
    def test_o_login_diz_QUE_FOI_A_AGENCIA(self):
        """"Usuário desativado" faz a pessoa ligar perguntando da conta dela,
        quando o que houve foi com a agência."""
        self.agencia.status = 'inactive'
        self.agencia.save()
        r = APIClient().post('/api/users/login/', {'email': 'ana.ag@x.com', 'password': 'Senha!2345'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Deparis Turismo', r.json()['error'])
        self.assertIn('indisponível', r.json()['error'])

    def test_a_porta_fecha_mesmo_se_a_conta_ficou_ativa_por_engano(self):
        """A regra não depende de o dado estar certo: se uma linha escapar por
        um caminho novo, o login confere de novo e barra."""
        self.agencia.status = 'inactive'
        self.agencia.save()
        User.objects.filter(pk=self.pessoa.pk).update(is_active=True)   # sem passar pelo sinal
        r = APIClient().post('/api/users/login/', {'email': 'ana.ag@x.com', 'password': 'Senha!2345'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('indisponível', r.json()['error'])

    def test_agencia_no_ar_continua_deixando_entrar(self):
        r = APIClient().post('/api/users/login/', {'email': 'ana.ag@x.com', 'password': 'Senha!2345'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)


class NaoEnvenenaOUsuarioTest(TestCase):
    """A REGRA NÃO PODE DEIXAR RASTRO NO OBJETO DO USUÁRIO.

    O sinal roda em qualquer ponto do programa — inclusive no meio de uma
    requisição que ainda vai conceder permissões. Ele lê a linha de permissões
    da pessoa, e é aí que mora a armadilha: passar `user=` a um `get_or_create`
    faz o Django guardar aquela linha DENTRO do objeto do usuário. Quem
    concedesse uma permissão depois gravava no banco e continuava lendo a linha
    de antes — permissão concedida e negada ao mesmo tempo.

    Foi assim que quatro testes de reserva e de passageiro caíram quando a
    regra entrou. Este aqui é o que impede a volta.
    """

    def test_conceder_permissao_DEPOIS_do_vinculo_vale(self):
        from users_api.permissions import has_any_perm
        agencia = Agency.objects.create(name='Agência X', status='active')
        pessoa = criar_usuario('vend')
        AgencyMember.objects.create(agency=agencia, user=pessoa)   # dispara o sinal

        perms = UserPermissions.objects.get(user=pessoa)
        perms.reservas_create = True
        perms.save(update_fields=['reservas_create'])

        self.assertTrue(has_any_perm(pessoa, 'reservas_create'),
                        'o objeto do usuário ficou com a linha de permissões velha grudada')
