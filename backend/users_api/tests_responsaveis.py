"""O seletor de "Responsável" de Leads e Currículos (`/api/users/responsaveis/`).

O bug que ele fecha: a tela chamava a listagem de usuários, que é de quem
ADMINISTRA usuários. Quem só atende leads (ou só tria currículos) levava 403,
o seletor ficava vazio e ninguém conseguia assumir nada. Os testes travam as
duas metades da regra — quem atende entra, quem não atende não — e o que a
resposta NÃO pode carregar, já que ela sai para quem não pode ver usuários.
"""
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from users_api.models import UserPermissions

URL = '/api/users/responsaveis/'


@override_settings(RATELIMIT_ENABLE=False)
class SeletorDeResponsavelTest(APITestCase):
    def setUp(self):
        self.interno = User.objects.create_user('ana', 'ana@x.com', 'Senha!2345',
                                                first_name='Ana', last_name='Souza')

    def _usuario(self, nome, **perms):
        u = User.objects.create_user(nome, f'{nome}@x.com', 'Senha!2345')
        UserPermissions.objects.update_or_create(user=u, defaults=perms)
        return u

    def _ids(self, r):
        return {linha['id'] for linha in r.json()}

    def test_quem_atende_leads_sem_ver_usuarios_recebe_a_lista(self):
        self.client.force_authenticate(self._usuario('atende', leads_edit=True))
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertIn(self.interno.id, self._ids(r))

    def test_quem_tria_curriculos_sem_ver_usuarios_recebe_a_lista(self):
        self.client.force_authenticate(self._usuario('tria', curriculos_edit=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_quem_so_le_leads_ou_curriculos_nao_recebe(self):
        """Ler não é atender: quem não pode trocar o responsável não tem por
        que baixar a lista de quem trabalha na operadora."""
        self.client.force_authenticate(self._usuario('le', leads_view=True, curriculos_view=True))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_sem_permissao_nenhuma_nao_recebe(self):
        self.client.force_authenticate(self._usuario('nada'))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_anonimo_nao_recebe(self):
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_resposta_so_tem_id_e_nome(self):
        self.client.force_authenticate(self._usuario('atende', leads_edit=True))
        linha = next(u for u in self.client.get(URL).json() if u['id'] == self.interno.id)
        self.assertEqual(linha, {'id': self.interno.id, 'full_name': 'Ana Souza'})

    def test_so_equipe_interna_ativa_e_fora_da_lixeira(self):
        inativo = User.objects.create_user('inativo', 'i@x.com', 'Senha!2345', is_active=False)
        excluido = self._usuario('excluido', is_deleted=True)
        de_agencia = User.objects.create_user('agencia', 'a@x.com', 'Senha!2345')
        AgencyMember.objects.create(user=de_agencia, agency=Agency.objects.create(name='Agência X'))

        self.client.force_authenticate(self._usuario('atende', leads_edit=True))
        ids = self._ids(self.client.get(URL))
        self.assertIn(self.interno.id, ids)
        self.assertNotIn(inativo.id, ids)
        self.assertNotIn(excluido.id, ids)
        self.assertNotIn(de_agencia.id, ids)


@override_settings(RATELIMIT_ENABLE=False)
class ResponsavelGravadoTest(APITestCase):
    """A mesma regra da lista vale no PATCH: a API não aceita dono de fora da equipe."""
    def setUp(self):
        from leads.models import Lead
        from curriculos.models import Curriculo
        self.lead = Lead.objects.create(perfil='viajante', origem='contato', nome='Maria', email='m@x.com')
        self.cv = Curriculo.objects.create(nome='João', email='j@x.com')
        atende = User.objects.create_user('atende', 'at@x.com', 'Senha!2345')
        UserPermissions.objects.update_or_create(user=atende, defaults=dict(
            leads_view=True, leads_edit=True, curriculos_view=True, curriculos_edit=True))
        self.client.force_authenticate(atende)
        self.interno = User.objects.create_user('ana', 'ana@x.com', 'Senha!2345')
        self.de_agencia = User.objects.create_user('agencia', 'a@x.com', 'Senha!2345')
        AgencyMember.objects.create(user=self.de_agencia, agency=Agency.objects.create(name='Agência X'))

    def _patch(self, url, responsavel):
        return self.client.patch(url, {'responsavel': responsavel}, format='json')

    def test_interno_pode_assumir(self):
        self.assertEqual(self._patch(f'/api/leads/{self.lead.pk}/', self.interno.pk).status_code, 200)
        self.assertEqual(self._patch(f'/api/curriculos/{self.cv.pk}/', self.interno.pk).status_code, 200)

    def test_usuario_de_agencia_nao_pode_ser_responsavel(self):
        self.assertEqual(self._patch(f'/api/leads/{self.lead.pk}/', self.de_agencia.pk).status_code, 400)
        self.assertEqual(self._patch(f'/api/curriculos/{self.cv.pk}/', self.de_agencia.pk).status_code, 400)

    def test_inativo_nao_pode_ser_responsavel(self):
        inativo = User.objects.create_user('inativo', 'i@x.com', 'Senha!2345', is_active=False)
        self.assertEqual(self._patch(f'/api/leads/{self.lead.pk}/', inativo.pk).status_code, 400)

    def test_manter_o_dono_antigo_nao_trava_a_anotacao(self):
        """Quem já era dono e saiu da equipe continua gravável: anotar não exige trocar o dono."""
        self.lead.responsavel = self.de_agencia
        self.lead.save()
        r = self.client.patch(f'/api/leads/{self.lead.pk}/',
                              {'responsavel': self.de_agencia.pk, 'observacoes': 'liguei'}, format='json')
        self.assertEqual(r.status_code, 200)

    def test_ninguem_assumiu_vale(self):
        self.assertEqual(self._patch(f'/api/leads/{self.lead.pk}/', None).status_code, 200)
