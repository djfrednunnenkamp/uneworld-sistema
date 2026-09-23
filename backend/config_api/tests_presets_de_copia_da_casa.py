"""OS PRESETS DE CÓPIA DA CASA.

A operadora define UMA vez o que sai no "Copiar dados" da lista de passageiros,
e todo mundo recebe pronto. Duas frases do domínio mandam aqui:

· "Todo mundo tem de ver" — quem copia a lista precisa da barra, e ela não
  guarda dado de ninguém, só nomes de campo. Ler não exige permissão de
  Configurações; MEXER exige.
· "Preset que não copia nada é lixo" — na barra ele seria um botão que não faz
  nada, e o usuário clicaria duas vezes achando que travou.

E a regra que parece um buraco e não é: as chaves NÃO são conferidas contra
catálogo nenhum. Elas são do front e mudam com ele — recusar aqui uma chave que
sumiu faria um deploy do front esvaziar os presets de todo mundo em silêncio.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigCopyPreset
from users_api.models import UserPermissions


class PresetsDeCopiaDaCasaTest(TestCase):
    URL = '/api/config/copy-presets/'

    def setUp(self):
        self.admin = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.admin.is_superuser = self.admin.is_staff = True
        self.admin.save()
        UserPermissions.objects.get_or_create(user=self.admin)
        self.comum = User.objects.create_user('ze', 'ze@x.com', 'pw12345678')
        UserPermissions.objects.get_or_create(user=self.comum)

        self.cli = APIClient()
        self.cli.force_authenticate(self.admin)

    def _novo(self, **extra):
        corpo = {'name': 'Aérea', 'fields': ['nome', 'birth_date'], 'totals': [], 'format': 'tabela'}
        corpo.update(extra)
        return self.cli.post(self.URL, corpo, format='json')

    # ── Quem vê ─────────────────────────────────────────────────────────────
    def test_qualquer_usuario_logado_enxerga_os_presets(self):
        """É o ponto da funcionalidade: o vendedor sem acesso a Configurações
        abre a lista e a barra da casa está lá."""
        self._novo()
        cli = APIClient(); cli.force_authenticate(self.comum)
        r = cli.get(self.URL)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p['name'] for p in r.data], ['Aérea'])

    def test_quem_nao_esta_logado_nao_ve(self):
        self.assertIn(APIClient().get(self.URL).status_code, (401, 403))

    # ── Quem mexe ───────────────────────────────────────────────────────────
    def test_usuario_comum_nao_cria_nem_apaga(self):
        p = ConfigCopyPreset.objects.create(name='Hotel', fields=['nome'])
        cli = APIClient(); cli.force_authenticate(self.comum)
        self.assertEqual(cli.post(self.URL, {'name': 'X', 'fields': ['nome']}, format='json').status_code, 403)
        self.assertEqual(cli.delete(f'{self.URL}{p.id}/').status_code, 403)
        self.assertTrue(ConfigCopyPreset.objects.filter(pk=p.pk).exists())

    def test_permissao_de_editar_libera_criar(self):
        perms = self.comum.permissions
        perms.settings_copy_presets_view = True
        perms.settings_copy_presets_edit = True
        perms.save()
        cli = APIClient(); cli.force_authenticate(self.comum)
        r = cli.post(self.URL, {'name': 'Hotel', 'fields': ['nome']}, format='json')
        self.assertEqual(r.status_code, 201, r.data)

    # ── O conteúdo ──────────────────────────────────────────────────────────
    def test_preset_vazio_e_recusado_dizendo_por_que(self):
        r = self._novo(fields=[], totals=[])
        self.assertEqual(r.status_code, 400)
        self.assertIn('ao menos um campo', str(r.data))

    def test_so_totais_ja_e_um_preset_valido(self):
        """O resumo do grupo — "3 acima de 60" — é cópia útil sozinho."""
        r = self._novo(name='Resumo', fields=[], totals=['acima_60'])
        self.assertEqual(r.status_code, 201, r.data)

    def test_chave_desconhecida_entra_sem_reclamar(self):
        """O catálogo é do front. O pop-up ignora o que não conhece; o servidor
        recusar aqui esvaziaria os presets num deploy do front."""
        r = self._novo(fields=['campo_que_ainda_nao_existe'])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['fields'], ['campo_que_ainda_nao_existe'])

    def test_lixo_na_lista_e_limpado(self):
        r = self._novo(fields=['nome', 'nome', 42, None, '', 'cpf'])
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(r.data['fields'], ['nome', 'cpf'], 'sem repetidas, sem não-texto, sem vazias')

    def test_nome_nao_se_repete(self):
        self.assertEqual(self._novo().status_code, 201)
        self.assertEqual(self._novo().status_code, 400)

    def test_a_ordem_manda_na_barra(self):
        """Ordem alfabética não sabe qual é o preset mais usado da casa."""
        ConfigCopyPreset.objects.create(name='Zebra', fields=['nome'], order=1)
        ConfigCopyPreset.objects.create(name='Aérea', fields=['nome'], order=9)
        self.assertEqual([p['name'] for p in self.cli.get(self.URL).data], ['Zebra', 'Aérea'])

    def test_editar_um_preset_existente(self):
        p = ConfigCopyPreset.objects.create(name='Aérea', fields=['nome'])
        r = self.cli.patch(f'{self.URL}{p.id}/', {'fields': ['nome', 'cpf']}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        p.refresh_from_db()
        self.assertEqual(p.fields, ['nome', 'cpf'])

    def test_esvaziar_um_preset_editando_tambem_e_recusado(self):
        p = ConfigCopyPreset.objects.create(name='Aérea', fields=['nome'])
        r = self.cli.patch(f'{self.URL}{p.id}/', {'fields': []}, format='json')
        self.assertEqual(r.status_code, 400)
