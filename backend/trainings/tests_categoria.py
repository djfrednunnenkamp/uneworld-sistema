"""A CATEGORIA DO TREINAMENTO VEM DE UMA LISTA.

Pedido do Fred (29/09/2026): *"essa categoria tem que ser gerada lá nas
configurações do sistema, nas categorias dos treinamentos. E daí aqui vai ser
um dropdown no padrão do sistema, que daí eu escolho"*.

Era texto livre, e texto livre vira "Vendas", "vendas", "Venda " e "Vendas
(2024)" na mesma lista. Agora a lista é cadastrada em Configurações; o
treinamento guarda o NOME escolhido (como o item de custo já fazia), e o que
estava escrito antes virou a primeira versão da lista, por migração.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigSpeaker, ConfigTrainingCategory
from trainings.models import Training
from users_api.models import UserPermissions


class CategoriaDeTreinamentoTest(TestCase):
    URL = '/api/config/training-categories/'

    def setUp(self):
        self.u = User.objects.create_user('quem_cadastra', 'q@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.trainings_view = True
        p.trainings_create = True
        p.trainings_edit = True
        p.save()
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)
        ConfigTrainingCategory.objects.create(name='Vendas')
        ConfigTrainingCategory.objects.create(name='Produto')

    # ── quem lê, quem escreve ───────────────────────────────────────────────
    def test_quem_cadastra_treinamento_enxerga_a_lista(self):
        """Sem isto o campo abriria VAZIO justamente para quem usa a tela: o
        cadastro de treinamento não exige permissão de Configurações."""
        r = self.cli.get(self.URL)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual([c['name'] for c in r.json()], ['Produto', 'Vendas'], 'em ordem alfabética')

    def test_quem_nao_cuida_das_configuracoes_nao_cria_categoria(self):
        r = self.cli.post(self.URL, {'name': 'Inventada'}, format='json')
        self.assertEqual(r.status_code, 403, r.content)
        self.assertFalse(ConfigTrainingCategory.objects.filter(name='Inventada').exists())

    def test_quem_cuida_das_configuracoes_cria_edita_e_apaga(self):
        dono = User.objects.create_user('config', 'c@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=dono)
        p.settings_training_categories_view = True
        p.settings_training_categories_edit = True
        p.settings_training_categories_delete = True
        p.save()
        cli = APIClient()
        cli.force_authenticate(dono)

        r = cli.post(self.URL, {'name': 'Onboarding'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        novo = r.json()['id']
        self.assertEqual(cli.patch(f'{self.URL}{novo}/', {'name': 'Integração'}, format='json').status_code, 200)
        self.assertEqual(cli.delete(f'{self.URL}{novo}/').status_code, 204)
        self.assertFalse(ConfigTrainingCategory.objects.filter(pk=novo).exists())

    def test_nao_existe_a_mesma_categoria_duas_vezes(self):
        dono = User.objects.create_user('config2', 'c2@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=dono)
        p.settings_training_categories_edit = True
        p.save()
        cli = APIClient()
        cli.force_authenticate(dono)
        self.assertEqual(cli.post(self.URL, {'name': 'Vendas'}, format='json').status_code, 400)

    # ── o treinamento guarda o nome escolhido ───────────────────────────────
    def test_o_treinamento_guarda_a_categoria_escolhida(self):
        r = self.cli.post('/api/trainings/', {'title': 'Como vender', 'category': 'Vendas'}, format='multipart')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Training.objects.get(pk=r.json()['id']).category, 'Vendas')

    def test_a_lista_de_treinamentos_continua_filtrando_por_categoria(self):
        Training.objects.create(title='A', category='Vendas')
        Training.objects.create(title='B', category='Produto')
        r = self.cli.get('/api/trainings/?category=vendas')
        self.assertEqual([t['title'] for t in r.json()['results']], ['A'],
                         'o filtro é por nome e não diferencia maiúsculas')


class CategoriasQueJaExistiamTest(TestCase):
    """A LISTA NASCE COM O QUE JÁ ESTAVA ESCRITO (migração `config_api/0174`).

    Sem isto, a tela de Configurações apareceria vazia num sistema que já usa
    categorias — e o primeiro treinamento editado perderia a sua, porque o
    valor gravado não casaria com nenhuma opção.

    O teste roda a FUNÇÃO da migração contra os modelos de verdade: é o mesmo
    código que o `migrate` executa, e é onde o erro estaria.
    """

    def _rodar_a_migracao(self):
        import importlib
        from django.apps import apps
        modulo = importlib.import_module('config_api.migrations.0174_categorias_que_ja_existiam')
        modulo.semear(apps, None)

    def test_cada_categoria_escrita_vira_uma_linha_da_lista(self):
        Training.objects.create(title='A', category='Vendas')
        Training.objects.create(title='B', category='Produto')
        Training.objects.create(title='C', category='')
        self._rodar_a_migracao()
        self.assertEqual(sorted(ConfigTrainingCategory.objects.values_list('name', flat=True)),
                         ['Produto', 'Vendas'])

    def test_as_variacoes_da_MESMA_categoria_viram_UMA_linha(self):
        """"Vendas", "vendas" e "Vendas " são a mesma coisa para quem lê a tela.
        Três linhas seria começar a lista já suja — e fica a grafia MAIS USADA,
        que é a que a casa escreve de verdade."""
        Training.objects.create(title='A', category='Vendas')
        Training.objects.create(title='B', category='vendas')
        Training.objects.create(title='C', category='Vendas ')
        self._rodar_a_migracao()
        self.assertEqual(list(ConfigTrainingCategory.objects.values_list('name', flat=True)), ['Vendas'])

    def test_a_grafia_que_fica_e_a_mais_usada(self):
        for i in range(3):
            Training.objects.create(title=f'maiuscula {i}', category='Vendas')
        Training.objects.create(title='minuscula', category='vendas')
        self._rodar_a_migracao()
        self.assertEqual(list(ConfigTrainingCategory.objects.values_list('name', flat=True)), ['Vendas'])

    def test_os_treinamentos_passam_a_escrever_a_grafia_da_lista(self):
        """Senão o campo do cadastro abriria sem opção escolhida — o valor
        gravado não casaria com nenhuma linha."""
        Training.objects.create(title='A', category='Vendas')
        Training.objects.create(title='A2', category='Vendas')
        b = Training.objects.create(title='B', category='vendas ')
        self._rodar_a_migracao()
        b.refresh_from_db()
        self.assertEqual(b.category, 'Vendas')

    def test_rodar_duas_vezes_nao_duplica(self):
        Training.objects.create(title='A', category='Vendas')
        self._rodar_a_migracao()
        self._rodar_a_migracao()
        self.assertEqual(ConfigTrainingCategory.objects.count(), 1)


class PalestranteTest(TestCase):
    """O PALESTRANTE TAMBÉM VEM DE UMA LISTA — e pode ser criado de dentro do
    cadastro do treinamento.

    Pedido do Fred (29/09/2026): *"o cadastro de palestrantes tem que ser um
    cadastro também que vem lá nas configurações, só que eu tenho que poder
    adicionar ele por aqui: um botãozinho adicionar palestrante, adiciona a
    pessoa, ele já vai lá pras configurações e automaticamente é selecionado"*.

    É a única lista de Configurações que se pode ACRESCENTAR de fora dela, e a
    razão é onde a falta é descoberta: procurando o nome e não achando, no meio
    do cadastro. Mandar a pessoa até Configurações (onde pode nem ter
    permissão) para digitar um nome é a volta que faz alguém desistir e voltar
    a escrever livre.
    """
    URL = '/api/config/speakers/'

    def setUp(self):
        self.u = User.objects.create_user('quem_cadastra', 'q@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.trainings_view = True
        p.trainings_create = True
        p.trainings_edit = True
        p.save()
        self.cli = APIClient()
        self.cli.force_authenticate(self.u)
        ConfigSpeaker.objects.create(name='Marina Alves')

    def test_quem_cadastra_treinamento_CRIA_palestrante(self):
        r = self.cli.post(self.URL, {'name': 'João Silva'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(ConfigSpeaker.objects.filter(name='João Silva').exists())

    def test_mas_nao_renomeia_nem_apaga_os_que_ja_existem(self):
        """Criar um a mais não estraga nada de ninguém; renomear e apagar mexem
        no nome que OUTROS treinamentos já escolheram — isso segue sendo de
        Configurações."""
        alguem = ConfigSpeaker.objects.get(name='Marina Alves')
        self.assertEqual(self.cli.patch(f'{self.URL}{alguem.id}/', {'name': 'Outra'}, format='json').status_code, 403)
        self.assertEqual(self.cli.delete(f'{self.URL}{alguem.id}/').status_code, 403)

    def test_quem_so_cuida_das_configuracoes_faz_tudo(self):
        dono = User.objects.create_user('config_pal', 'cp@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=dono)
        p.settings_speakers_view = True
        p.settings_speakers_edit = True
        p.settings_speakers_delete = True
        p.save()
        cli = APIClient()
        cli.force_authenticate(dono)
        alguem = ConfigSpeaker.objects.get(name='Marina Alves')
        self.assertEqual(cli.patch(f'{self.URL}{alguem.id}/', {'name': 'Marina A.'}, format='json').status_code, 200)
        self.assertEqual(cli.delete(f'{self.URL}{alguem.id}/').status_code, 204)

    def test_quem_nao_mexe_com_treinamento_nem_com_configuracoes_nao_cria(self):
        estranho = User.objects.create_user('zé', 'z@x.com', 'pw12345678')
        UserPermissions.objects.get_or_create(user=estranho)
        cli = APIClient()
        cli.force_authenticate(estranho)
        self.assertEqual(cli.post(self.URL, {'name': 'Inventado'}, format='json').status_code, 403)

    def test_nao_existe_o_mesmo_palestrante_duas_vezes(self):
        self.assertEqual(self.cli.post(self.URL, {'name': 'Marina Alves'}, format='json').status_code, 400)

    def test_a_lista_volta_em_ordem_alfabetica(self):
        ConfigSpeaker.objects.create(name='Ana Souza')
        self.assertEqual([s['name'] for s in self.cli.get(self.URL).json()],
                         ['Ana Souza', 'Marina Alves'])
