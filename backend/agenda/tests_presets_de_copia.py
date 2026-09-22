"""PRESETS DO "COPIAR DADOS" — o que o servidor aceita guardar.

São do USUÁRIO: a mesma agência pede a mesma planilha em toda viagem, e a
escolha (campos + totais + formato, com um nome) não pertence a nenhuma lista.

O que o servidor NÃO faz aqui é tão importante quanto o que faz: ele não
confere se cada chave de campo existe no catálogo. O catálogo é do front e muda
com a tela; recusar uma chave que sumiu faria um deploy apagar os presets de
todo mundo em silêncio. O que ele protege é o banco — tipo, tamanho e
quantidade — e o que não teria como ser usado (preset sem nome ou sem nada
dentro).
"""
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase


class PresetsDeCopiaTest(APITestCase):
    URL = '/api/agenda/preferences/'

    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.client = APIClient()
        self.client.force_authenticate(self.u)

    def _salvar(self, presets):
        r = self.client.patch(self.URL, {'copy_presets': presets}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        return r.data['copy_presets']

    def test_guarda_e_devolve_o_preset(self):
        salvos = self._salvar([{
            'nome': 'Planilha da aérea', 'campos': ['nome_completo', 'nascimento'],
            'totais': ['acima60'], 'formato': 'tabela',
        }])
        self.assertEqual(salvos, [{
            'nome': 'Planilha da aérea', 'campos': ['nome_completo', 'nascimento'],
            'totais': ['acima60'], 'formato': 'tabela',
        }])
        # E persiste: é preferência, não estado de tela.
        r = self.client.get(self.URL)
        self.assertEqual(r.data['copy_presets'][0]['nome'], 'Planilha da aérea')

    def test_preset_sem_nome_ou_vazio_nao_entra(self):
        """Sem nome não há botão para clicar; sem nada dentro copiaria nada."""
        self.assertEqual(self._salvar([
            {'nome': '   ', 'campos': ['nome_completo']},
            {'nome': 'Vazio', 'campos': [], 'totais': []},
            {'nome': 'Vale', 'campos': ['cpf']},
        ]), [{'nome': 'Vale', 'campos': ['cpf'], 'totais': [], 'formato': 'linhas'}])

    def test_formato_desconhecido_vira_o_padrao(self):
        salvos = self._salvar([{'nome': 'X', 'campos': ['cpf'], 'formato': 'pdf'}])
        self.assertEqual(salvos[0]['formato'], 'linhas')

    def test_chave_repetida_e_lixo_saem_da_lista(self):
        salvos = self._salvar([{'nome': 'X', 'campos': ['cpf', 'cpf', 42, None, '', 'rg']}])
        self.assertEqual(salvos[0]['campos'], ['cpf', 'rg'])

    def test_chave_que_o_front_nao_conhece_mais_continua_guardada(self):
        """O catálogo é da TELA. Recusar aqui uma chave que sumiu faria um deploy
        do front esvaziar o preset de todo mundo, calado — o pop-up ignora o que
        não conhece, que é o comportamento certo."""
        salvos = self._salvar([{'nome': 'Antigo', 'campos': ['campo_que_nao_existe_mais']}])
        self.assertEqual(salvos[0]['campos'], ['campo_que_nao_existe_mais'])

    def test_ha_tetos_de_tamanho_e_quantidade(self):
        muitos = [{'nome': f'P{i}', 'campos': ['cpf']} for i in range(60)]
        self.assertEqual(len(self._salvar(muitos)), 30)
        comprido = self._salvar([{'nome': 'N' * 200, 'campos': ['cpf'] * 5}])
        self.assertEqual(len(comprido[0]['nome']), 40)

    def test_lixo_no_lugar_da_lista_e_recusado(self):
        r = self.client.patch(self.URL, {'copy_presets': {'nao': 'é lista'}}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_item_que_nao_e_objeto_e_ignorado(self):
        self.assertEqual(self._salvar(['texto solto', 7, None, {'nome': 'Ok', 'campos': ['cpf']}]),
                         [{'nome': 'Ok', 'campos': ['cpf'], 'totais': [], 'formato': 'linhas'}])

    def test_os_presets_sao_de_cada_um(self):
        self._salvar([{'nome': 'Meu', 'campos': ['cpf']}])
        outro = User.objects.create_user('outro', 'o@x.com', 'pw12345678')
        self.client.force_authenticate(outro)
        r = self.client.get(self.URL)
        self.assertEqual(r.data['copy_presets'], [])
