"""A equipe da página de contato, agora vinda dos usuários.

Cobre o que o site depende: quem entra, quem fica de fora, a ordem e o formato
dos campos — porque o site já está no ar lendo esta resposta e não pode ser
publicado junto com o back-end.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from config_api.models import ConfigJobRole, ConfigTeam
from contacts.equipe_do_site import equipe_por_grupo
from users_api.models import UserPermissions

User = get_user_model()


def pessoa(nome, sobrenome, email, *, time=None, no_site=True, cargo=None,
           estados=None, ativo=True, telefone='', excluida=False):
    u = User.objects.create_user(username=email, email=email, password='x',
                                 first_name=nome, last_name=sobrenome, is_active=ativo)
    p, _ = UserPermissions.objects.get_or_create(user=u)
    p.team = time
    p.show_on_site = no_site
    p.job_role = cargo
    p.job_role_states = estados or []
    p.phone = telefone
    p.is_deleted = excluida
    p.save()
    return u


class EquipeDoSiteTest(TestCase):
    def setUp(self):
        self.fit = ConfigTeam.objects.create(name='TIME DE FIT', order=0)
        self.comercial = ConfigTeam.objects.create(name='TIME DE COMERCIAL', order=1)
        self.vendas = ConfigJobRole.objects.create(name='Vendas')
        self.promotor = ConfigJobRole.objects.create(name='Promotor', por_regiao=True)

    def test_agrupa_por_time_na_ordem_do_catalogo(self):
        pessoa('Luciano', 'Alves', 'luciano@x.com', time=self.comercial, cargo=self.vendas)
        pessoa('Fabiano', 'Nunes', 'fabiano@x.com', time=self.fit, cargo=self.vendas)

        grupos = equipe_por_grupo()
        self.assertEqual([g['name'] for g in grupos], ['TIME DE FIT', 'TIME DE COMERCIAL'])
        self.assertEqual([p['name'] for p in grupos[0]['people']], ['Fabiano Nunes'])
        self.assertEqual([p['name'] for p in grupos[1]['people']], ['Luciano Alves'])

    def test_dentro_do_time_a_ordem_e_pelo_nome(self):
        pessoa('Tati', 'Fontes', 'tati@x.com', time=self.fit)
        pessoa('Ana', 'Souza', 'ana@x.com', time=self.fit)
        pessoa('Mara', 'Lima', 'mara@x.com', time=self.fit)

        nomes = [p['name'] for p in equipe_por_grupo()[0]['people']]
        self.assertEqual(nomes, ['Ana Souza', 'Mara Lima', 'Tati Fontes'])

    def test_quem_fica_de_fora(self):
        """Sem grupo, sem o "no site", conta inativa ou excluída: não entra."""
        pessoa('Sem', 'Grupo', 'semgrupo@x.com', time=None)
        pessoa('Fora', 'DoSite', 'fora@x.com', time=self.fit, no_site=False)
        pessoa('Conta', 'Inativa', 'inativa@x.com', time=self.fit, ativo=False)
        pessoa('Conta', 'Excluida', 'excluida@x.com', time=self.fit, excluida=True)

        self.assertEqual(equipe_por_grupo(), [])

    def test_grupo_vazio_nao_vira_secao(self):
        """Grupo cadastrado sem ninguém dentro não aparece — uma seção vazia na
        página é pior que a ausência dela."""
        pessoa('Fabiano', 'Nunes', 'fabiano@x.com', time=self.fit)

        grupos = equipe_por_grupo()
        self.assertEqual([g['name'] for g in grupos], ['TIME DE FIT'])

    def test_cargo_e_regiao_vem_do_usuario(self):
        pessoa('Rejane', 'Dias', 'rejane@x.com', time=self.fit,
               cargo=self.promotor, estados=['SC', 'RS'], telefone='+55 51 99630-1670')

        p = equipe_por_grupo()[0]['people'][0]
        self.assertEqual(p['role_effective'], 'Promotor')
        # Ordem oficial dos estados, e o "e" antes do último.
        self.assertEqual(p['region_effective'], 'RS e SC')
        self.assertEqual(p['phone'], '+55 51 99630-1670')

    def test_um_estado_sai_sozinho_e_sem_cargo_fica_vazio(self):
        pessoa('Cris', 'Silva', 'cris@x.com', time=self.fit,
               cargo=self.promotor, estados=['PR'])
        pessoa('Zane', 'Silveira', 'zane@x.com', time=self.comercial)

        fit = equipe_por_grupo()[0]['people'][0]
        comercial = equipe_por_grupo()[1]['people'][0]
        self.assertEqual(fit['region_effective'], 'PR')
        self.assertEqual(comercial['role_effective'], '')
        self.assertEqual(comercial['region_effective'], '')

    def test_o_formato_que_o_site_le(self):
        """O site (uneworld-lp, lib/contatos.ts) já está no ar lendo estes
        campos — nenhum pode faltar."""
        pessoa('Fabiano', 'Nunes', 'fabiano@x.com', time=self.fit, cargo=self.vendas)

        grupo = equipe_por_grupo()[0]
        for campo in ('id', 'name', 'order', 'is_active', 'people'):
            self.assertIn(campo, grupo)
        p = grupo['people'][0]
        for campo in ('id', 'name', 'email', 'phone', 'whatsapp_number', 'role',
                      'role_effective', 'region', 'region_effective', 'photo',
                      'photo_url', 'show_on_site', 'order', 'is_active'):
            self.assertIn(campo, p)
        # O usuário tem um telefone só: o WhatsApp sai vazio e o site cai nele.
        self.assertEqual(p['whatsapp_number'], '')
        self.assertTrue(p['show_on_site'])


class MigracaoDosGruposTest(TestCase):
    """A migração de dados não é executada aqui (o banco de teste já nasce
    migrado), mas a REGRA que ela aplica é a mesma testada acima: o grupo do
    usuário passa a decidir a página. O que este teste garante é que um grupo
    criado com o nome de um departamento antigo funciona sem nenhum ajuste."""

    def test_grupo_com_nome_de_departamento_antigo_funciona(self):
        time = ConfigTeam.objects.create(name='ONLINE E INFOTERA', order=3)
        pessoa('Francyne', 'Melo', 'francyne@x.com', time=time)

        grupos = equipe_por_grupo()
        self.assertEqual(grupos[0]['name'], 'ONLINE E INFOTERA')
        self.assertEqual(grupos[0]['people'][0]['name'], 'Francyne Melo')


class OQueOSiteMostraTest(TestCase):
    """As três marcas ao lado do "aparecer no site" (pedido do Fred, 30/09/2026).

    O que está desmarcado não sai VAZIO na página: some da resposta. Esta é a
    resposta que o build do site lê — um telefone que ninguém quer publicado
    não tem por que atravessar a rede.
    """

    def setUp(self):
        self.time = ConfigTeam.objects.create(name='TIME DE FIT', order=0)

    def _ana(self, **marcas):
        u = pessoa('Ana', 'Silva', 'ana@uneworld.com.br', time=self.time, telefone='(51) 99999-0000')
        p = u.permissions
        for k, v in marcas.items():
            setattr(p, k, v)
        p.save()
        return equipe_por_grupo()[0]['people'][0]

    def test_de_saida_o_site_mostra_tudo(self):
        """Quem acabou de ser mandado para a página vai com a ficha inteira —
        desligar é a exceção, e por isso é quem cadastra que desmarca."""
        d = self._ana()
        self.assertEqual(d['email'], 'ana@uneworld.com.br')
        self.assertEqual(d['phone'], '(51) 99999-0000')

    def test_telefone_desmarcado_nao_viaja(self):
        d = self._ana(site_show_phone=False)
        self.assertEqual(d['phone'], '')
        self.assertEqual(d['whatsapp_number'], '')
        # E só o telefone: desmarcar um não pode apagar os outros.
        self.assertEqual(d['email'], 'ana@uneworld.com.br')

    def test_email_desmarcado_nao_viaja(self):
        d = self._ana(site_show_email=False)
        self.assertEqual(d['email'], '')
        self.assertEqual(d['phone'], '(51) 99999-0000')

    def test_foto_desmarcada_nao_viaja(self):
        d = self._ana(site_show_photo=False)
        self.assertEqual(d['photo'], '')
        self.assertEqual(d['photo_url'], '')

    def test_desmarcar_nao_tira_a_pessoa_da_pagina(self):
        """As marcas dizem o QUE aparece, não SE aparece — quem some da página
        é quem desliga o "aparecer no site", e só."""
        d = self._ana(site_show_phone=False, site_show_email=False, site_show_photo=False)
        self.assertEqual(d['name'], 'Ana Silva')
        self.assertTrue(d['show_on_site'])
