"""O seletor de usuário que busca no SERVIDOR (`/api/users/seletor/`).

O problema que ele fecha: toda tela com um campo "escolha uma pessoa" chamava
`/api/users/` e filtrava no navegador. Com 2.100 usuários são megabytes por
abertura de pop-up — e quem trava é o navegador, não o servidor.

Estes testes travam o que o front vai passar a depender:
  · quem pode e quem NÃO pode (a lista de e-mails da operadora não é de graça
    para qualquer conta autenticada);
  · o formato exato da resposta (quatro campos, nada mais);
  · a busca ignorando acento, nos dois sentidos;
  · o teto do `page_size` (pedir 5.000 não pode virar "manda a base toda");
  · `ids` resolvendo o rótulo de quem já está escolhido — inclusive de quem
    saiu da empresa, senão o formulário mostra "Usuário #37".
"""
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase

from agencies.models import Agency, AgencyMember
from users_api.models import UserPermissions
from users_api.views import SELETOR_PAGE_SIZE, SELETOR_PAGE_SIZE_MAX

URL = '/api/users/seletor/'


def criar(nome, email=None, **campos):
    return User.objects.create_user(nome, email or f'{nome}@x.com', 'Senha!2345', **campos)


def com_permissoes(nome, **perms):
    u = criar(nome)
    UserPermissions.objects.update_or_create(user=u, defaults=perms)
    return u


@override_settings(RATELIMIT_ENABLE=False)
class QuemPodeUsarOSeletorTest(APITestCase):
    def test_quem_administra_usuarios_entra(self):
        self.client.force_authenticate(com_permissoes('admin', users_view=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_quem_filtra_o_log_por_usuario_entra(self):
        """O filtro "usuário" do Log é um seletor de usuário como qualquer outro."""
        self.client.force_authenticate(com_permissoes('auditor', log_view=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_quem_compartilha_documento_entra(self):
        self.client.force_authenticate(com_permissoes('drive', documentos_share=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_quem_edita_lista_de_passageiros_entra(self):
        """Os avisos da lista são endereçados a pessoas escolhidas num seletor."""
        self.client.force_authenticate(com_permissoes('listas', lists_edit=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_quem_faz_contrato_entra(self):
        self.client.force_authenticate(com_permissoes('contrato', contracts_edit=True))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_superusuario_entra(self):
        self.client.force_authenticate(User.objects.create_superuser('chefe', 'c@x.com', 'Senha!2345'))
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_autenticado_sem_nenhuma_permissao_nao_entra(self):
        """Estar logado não basta: sem nenhuma tela de seletor, não há por que
        levar nome e e-mail de toda a operadora."""
        self.client.force_authenticate(com_permissoes('zé'))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_permissao_que_nao_tem_seletor_de_usuario_nao_entra(self):
        self.client.force_authenticate(com_permissoes('galeria', gallery_view=True))
        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_anonimo_nao_entra(self):
        self.assertIn(self.client.get(URL).status_code, (401, 403))


@override_settings(RATELIMIT_ENABLE=False)
class FormatoDaRespostaTest(APITestCase):
    def setUp(self):
        self.ana = criar('ana', 'ana@uneworld.com', first_name='Ana', last_name='Souza')
        self.client.force_authenticate(com_permissoes('admin', users_view=True))

    def test_envelope_tem_count_e_results_e_nada_mais(self):
        corpo = self.client.get(URL).json()
        self.assertEqual(set(corpo), {'count', 'results'})
        self.assertIsInstance(corpo['count'], int)

    def test_a_linha_tem_so_os_campos_do_seletor(self):
        """Foto, nome, e-mail — e DE ONDE a pessoa é. Nada de permissões, CPF
        ou datas: colunas que ninguém lê num menu e que engordam a resposta."""
        linha = next(u for u in self.client.get(URL).json()['results'] if u['id'] == self.ana.id)
        self.assertEqual(set(linha), {'id', 'full_name', 'email', 'avatar_url', 'operadora', 'agencia'})
        self.assertEqual(linha['full_name'], 'Ana Souza')
        self.assertEqual(linha['email'], 'ana@uneworld.com')
        self.assertIsNone(linha['avatar_url'])
        self.assertTrue(linha['operadora'], 'sem vínculo de agência é gente da casa')
        self.assertEqual(linha['agencia'], '')

    def test_sem_nome_cadastrado_o_rotulo_e_o_username(self):
        sem_nome = criar('semnome')
        linha = next(u for u in self.client.get(URL).json()['results'] if u['id'] == sem_nome.id)
        self.assertEqual(linha['full_name'], 'semnome')

    def test_inativo_e_lixeira_ficam_de_fora_da_busca(self):
        inativo = criar('inativo', is_active=False)
        excluido = com_permissoes('excluido', is_deleted=True)
        ids = {u['id'] for u in self.client.get(URL).json()['results']}
        self.assertIn(self.ana.id, ids)
        self.assertNotIn(inativo.id, ids)
        self.assertNotIn(excluido.id, ids)


@override_settings(RATELIMIT_ENABLE=False)
class BuscaTest(APITestCase):
    def setUp(self):
        self.andrea = criar('andrea', 'a.goncalves@x.com', first_name='Ândrea', last_name='Gonçalves')
        self.bruno = criar('bruno', 'bruno@x.com', first_name='Bruno', last_name='Silva')
        self.client.force_authenticate(com_permissoes('admin', users_view=True))

    def _ids(self, **params):
        r = self.client.get(URL, params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return {u['id'] for u in r.json()['results']}

    def test_sem_acento_acha_quem_tem_acento(self):
        self.assertEqual(self._ids(q='andrea'), {self.andrea.id})

    def test_com_acento_acha_quem_tem_acento(self):
        self.assertEqual(self._ids(q='Ândrea'), {self.andrea.id})

    def test_acento_no_sobrenome(self):
        self.assertEqual(self._ids(q='goncalves'), {self.andrea.id})

    def test_nome_e_sobrenome_juntos(self):
        """"andrea goncalves" casa `first_name` + `last_name`: cada palavra
        procurada em algum dos campos, não o texto inteiro num campo só."""
        self.assertEqual(self._ids(q='andrea goncalves'), {self.andrea.id})

    def test_acha_por_email_e_por_username(self):
        self.assertEqual(self._ids(q='bruno@x.com'), {self.bruno.id})
        self.assertEqual(self._ids(q='bruno'), {self.bruno.id})

    def test_quem_nao_casa_fica_de_fora(self):
        self.assertEqual(self._ids(q='zzzz'), set())

    def test_acha_pelo_cpf_com_ou_sem_pontuacao(self):
        """A página de Usuários procura por CPF (Fred, 30/09/2026); o seletor
        também — senão o mesmo termo acha numa tela e não acha na outra.
        A coluna guarda só os 11 dígitos e ninguém digita assim."""
        UserPermissions.objects.update_or_create(user=self.bruno, defaults={'cpf': '06930948004'})
        self.assertEqual(self._ids(q='06930948004'), {self.bruno.id})
        self.assertEqual(self._ids(q='069.309.480-04'), {self.bruno.id})
        self.assertEqual(self._ids(q='069309'), {self.bruno.id})

    def test_dois_digitos_nao_valem_como_documento(self):
        """"06" casaria meio cadastro e não estreita nada."""
        UserPermissions.objects.update_or_create(user=self.bruno, defaults={'cpf': '06930948004'})
        self.assertEqual(self._ids(q='06'), set())

    def test_acha_pelo_telefone(self):
        UserPermissions.objects.update_or_create(user=self.andrea, defaults={'phone': '(51) 99876-5432'})
        self.assertEqual(self._ids(q='99876'), {self.andrea.id})


@override_settings(RATELIMIT_ENABLE=False)
class PaginacaoTest(APITestCase):
    def setUp(self):
        for i in range(60):
            criar(f'pessoa{i:02d}', first_name='Pessoa', last_name=f'{i:02d}')
        self.client.force_authenticate(com_permissoes('admin', users_view=True))

    def _get(self, **params):
        r = self.client.get(URL, params)
        self.assertEqual(r.status_code, 200, r.content[:300])
        return r.json()

    def test_sem_q_devolve_a_primeira_pagina_e_nao_a_base_inteira(self):
        corpo = self._get()
        self.assertEqual(len(corpo['results']), SELETOR_PAGE_SIZE)
        self.assertGreater(corpo['count'], len(corpo['results']))

    def test_page_size_respeita_o_teto(self):
        """Pedir 5.000 não pode virar "manda a base toda" — é exatamente o que o
        seletor deixou de fazer."""
        corpo = self._get(page_size=5000)
        self.assertEqual(len(corpo['results']), SELETOR_PAGE_SIZE_MAX)

    def test_page_size_menor_que_o_teto_e_respeitado(self):
        self.assertEqual(len(self._get(page_size=5)['results']), 5)

    def test_page_size_ilegivel_cai_no_padrao(self):
        self.assertEqual(len(self._get(page_size='muitos')['results']), SELETOR_PAGE_SIZE)

    def test_a_segunda_pagina_traz_outras_pessoas(self):
        p1 = {u['id'] for u in self._get(page=1)['results']}
        p2 = {u['id'] for u in self._get(page=2)['results']}
        self.assertEqual(p1 & p2, set())

    def test_pagina_fora_do_intervalo_nao_estoura(self):
        self.assertEqual(self.client.get(URL, {'page': 9999}).status_code, 200)

    def test_a_ordem_e_de_nome(self):
        nomes = [u['full_name'] for u in self._get()['results'] if u['full_name'].startswith('Pessoa')]
        self.assertEqual(nomes, sorted(nomes))
        self.assertEqual(nomes[0], 'Pessoa 00')


@override_settings(RATELIMIT_ENABLE=False)
class IdsResolvemORotuloTest(APITestCase):
    def setUp(self):
        self.ana = criar('ana', first_name='Ana', last_name='Souza')
        self.bruno = criar('bruno', first_name='Bruno', last_name='Silva')
        self.client.force_authenticate(com_permissoes('admin', users_view=True))

    def test_ids_devolve_exatamente_os_pedidos(self):
        corpo = self.client.get(URL, {'ids': f'{self.ana.id},{self.bruno.id}'}).json()
        self.assertEqual({u['id'] for u in corpo['results']}, {self.ana.id, self.bruno.id})
        self.assertEqual(corpo['count'], 2)

    def test_ids_traz_o_rotulo_pronto(self):
        linha = self.client.get(URL, {'ids': str(self.ana.id)}).json()['results'][0]
        self.assertEqual(linha['full_name'], 'Ana Souza')

    def test_ids_resolve_quem_saiu_da_empresa(self):
        """O campo guardou o id; a pessoa foi desativada ou para a lixeira. O
        formulário tem de continuar desenhando o NOME dela."""
        inativo = criar('inativo', first_name='João', last_name='Ex', is_active=False)
        excluido = criar('excluido', first_name='Maria', last_name='Fora')
        UserPermissions.objects.update_or_create(user=excluido, defaults={'is_deleted': True})
        corpo = self.client.get(URL, {'ids': f'{inativo.id},{excluido.id}'}).json()
        self.assertEqual({u['full_name'] for u in corpo['results']}, {'João Ex', 'Maria Fora'})

    def test_ids_ignora_lixo_sem_derrubar(self):
        corpo = self.client.get(URL, {'ids': f'abc,,{self.ana.id},{self.ana.id}'}).json()
        self.assertEqual([u['id'] for u in corpo['results']], [self.ana.id])

    def test_ids_vazio_nao_devolve_a_base(self):
        corpo = self.client.get(URL, {'ids': ''}).json()
        self.assertEqual(corpo['results'], [])
        self.assertEqual(corpo['count'], 0)

    def test_ids_manda_mais_que_o_q(self):
        """Resolver rótulo não é buscar: com `ids`, o que foi digitado não filtra."""
        corpo = self.client.get(URL, {'ids': str(self.ana.id), 'q': 'bruno'}).json()
        self.assertEqual([u['id'] for u in corpo['results']], [self.ana.id])


@override_settings(RATELIMIT_ENABLE=False)
class EscopoDeAgenciaTest(APITestCase):
    """Usuário de agência não leva a lista de quem trabalha na operadora.

    Ele pode ter uma permissão de seletor (compartilhar documento, por exemplo)
    sem nunca ter tido acesso a `/api/users/` — o seletor não pode ser a porta
    dos fundos para o catálogo de e-mails da casa."""

    def setUp(self):
        self.agencia = Agency.objects.create(name='Agência X')
        self.de_fora = criar('interno', first_name='Ana', last_name='Operadora')
        self.colega = criar('colega', first_name='Bia', last_name='Agência')
        AgencyMember.objects.create(user=self.colega, agency=self.agencia)
        self.usuario = com_permissoes('agente', documentos_share=True)
        AgencyMember.objects.create(user=self.usuario, agency=self.agencia)

    def test_so_enxerga_gente_da_propria_agencia(self):
        self.client.force_authenticate(self.usuario)
        ids = {u['id'] for u in self.client.get(URL).json()['results']}
        self.assertIn(self.colega.id, ids)
        self.assertNotIn(self.de_fora.id, ids)

    def test_nem_por_id_alcanca_quem_e_de_fora(self):
        self.client.force_authenticate(self.usuario)
        corpo = self.client.get(URL, {'ids': str(self.de_fora.id)}).json()
        self.assertEqual(corpo['results'], [])


@override_settings(RATELIMIT_ENABLE=False)
class OperadoraVemPrimeiroTest(APITestCase):
    """A EQUIPE DA CASA ABRE A LISTA.

    Pedido do Fred (29/09/2026), no filtro de usuário do Log: *"quero diferença
    entre os usuários da operadora e os de agência; as primeiras opções são
    sempre os da operadora"*. E é assim que se procura: quem fez alguma coisa
    no sistema é, quase sempre, alguém de dentro — mas a ordem alfabética punha
    duas mil contas de agência na frente e a primeira página não tinha ninguém
    da casa.
    """

    def setUp(self):
        self.agencia = Agency.objects.create(name='Deparis Turismo')
        # Nomes escolhidos para que a ordem alfabética CONTRARIE a desejada.
        self.de_agencia = criar('ana_ag', 'ana@deparistur.com.br', first_name='Ana', last_name='Alves')
        AgencyMember.objects.create(user=self.de_agencia, agency=self.agencia)
        self.da_casa = criar('zeca', 'zeca@uneworld.com.br', first_name='Zeca', last_name='Zarpa')
        self.client.force_authenticate(com_permissoes('admin', users_view=True))

    def _lista(self, **params):
        return self.client.get(URL, params).json()['results']

    def test_quem_e_da_casa_vem_antes_de_quem_e_de_agencia(self):
        nomes = [u['full_name'] for u in self._lista()]
        self.assertLess(nomes.index('Zeca Zarpa'), nomes.index('Ana Alves'),
                        'alfabeticamente a de agência viria primeiro — e é isso que não pode')

    def test_cada_linha_diz_de_onde_a_pessoa_e(self):
        """Sem o rótulo, dois nomes parecidos dos dois lados do balcão ficam
        indistinguíveis na lista."""
        por_nome = {u['full_name']: u for u in self._lista()}
        self.assertTrue(por_nome['Zeca Zarpa']['operadora'])
        self.assertEqual(por_nome['Zeca Zarpa']['agencia'], '')
        self.assertFalse(por_nome['Ana Alves']['operadora'])
        self.assertEqual(por_nome['Ana Alves']['agencia'], 'Deparis Turismo')

    def test_staff_com_vinculo_de_agencia_continua_sendo_da_casa(self):
        """É a mesma regra de `equipe_interna`: quem é staff/superusuário é da
        casa mesmo tendo um vínculo (acontece com quem administra a agência)."""
        chefe = criar('chefe', 'chefe@uneworld.com.br', first_name='Bia', last_name='Bastos', is_staff=True)
        AgencyMember.objects.create(user=chefe, agency=self.agencia)
        por_nome = {u['full_name']: u for u in self._lista()}
        self.assertTrue(por_nome['Bia Bastos']['operadora'])

    def test_a_busca_tambem_traz_a_casa_primeiro(self):
        """Procurar por um termo que casa dos dois lados não pode inverter a
        ordem — quem procura continua querendo a equipe primeiro."""
        criar('aninha_casa', 'aninha@uneworld.com.br', first_name='Ana', last_name='Nunes')
        nomes = [u['full_name'] for u in self._lista(q='ana')]
        self.assertEqual(nomes[0], 'Ana Nunes')
        self.assertIn('Ana Alves', nomes)

    def test_uma_consulta_so_para_os_nomes_das_agencias(self):
        """Vinte linhas por abertura de menu não podem virar vinte consultas."""
        for i in range(6):
            u = criar(f'ag{i}', f'ag{i}@x.com', first_name=f'Ag{i}', last_name='Silva')
            AgencyMember.objects.create(user=u, agency=self.agencia)
        with self.assertNumQueries(4):
            self.client.get(URL)

    def test_quem_atende_por_DUAS_agencias_aparece_UMA_vez(self):
        """A pergunta "é da casa?" olha os vínculos, e olhar vínculo junta
        tabela: sem cuidado, quem tem dois vínculos vira duas linhas na lista —
        e escolher qualquer uma das duas filtra a mesma pessoa."""
        outra = Agency.objects.create(name='Segunda Agência')
        AgencyMember.objects.create(user=self.de_agencia, agency=outra)
        nomes = [u['full_name'] for u in self._lista()]
        self.assertEqual(nomes.count('Ana Alves'), 1, nomes)
