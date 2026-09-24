"""Todo item de lista do roteiro tem id — venha ele de onde vier."""
import re

from django.test import TestCase

from core.listasDoRoteiro import CAMPOS_DE_LISTA, garantir_ids, novo_id

RE_ID = re.compile(r'data-id="([^"]+)"')


class GarantirIdsTest(TestCase):
    def test_poe_id_em_quem_nao_tem(self):
        html = '<ul><li>Jantar com tango</li><li>Passeios do dia livre</li></ul>'
        saida = garantir_ids(html)
        self.assertEqual(len(RE_ID.findall(saida)), 2)
        self.assertIn('Jantar com tango', saida)
        self.assertIn('Passeios do dia livre', saida)

    def test_quem_ja_tem_id_mantem_o_dele(self):
        """Trocar o id a cada gravação faria o custo dos Valores › Opcionais
        perder o alvo — que é o problema que este arquivo existe para evitar."""
        html = '<ul><li data-id="iabc123">Jantar</li></ul>'
        self.assertEqual(garantir_ids(html), html)

    def test_mistura_de_com_e_sem(self):
        html = '<ul><li data-id="iabc123">Jantar</li><li>Passeio</li></ul>'
        ids = RE_ID.findall(garantir_ids(html))
        self.assertEqual(len(ids), 2)
        self.assertIn('iabc123', ids)

    def test_os_outros_atributos_ficam(self):
        """Quantidade, posição no template e cláusulas de contrato viajam nos
        atributos do item: perder um deles ao acrescentar o id seria trocar um
        problema invisível por outro."""
        html = '<ul><li data-qtd="2" data-pos="rodape" data-cls="3,c_ab12">Almoço</li></ul>'
        saida = garantir_ids(html)
        for pedaco in ('data-qtd="2"', 'data-pos="rodape"', 'data-cls="3,c_ab12"'):
            self.assertIn(pedaco, saida)

    def test_o_texto_rico_do_item_volta_igual(self):
        html = '<ul><li>Jantar com <strong>espetáculo</strong> de <em>tango</em></li></ul>'
        self.assertIn('<strong>espetáculo</strong> de <em>tango</em>', garantir_ids(html))

    def test_vazio_continua_vazio(self):
        for entrada in ('', None, '<p>Texto corrido, sem lista</p>'):
            self.assertEqual(garantir_ids(entrada), entrada or '')

    def test_os_ids_nao_se_repetem(self):
        html = '<ul>' + '<li>Item</li>' * 40 + '</ul>'
        ids = RE_ID.findall(garantir_ids(html))
        self.assertEqual(len(ids), 40)
        self.assertEqual(len(set(ids)), 40)

    def test_o_feitio_do_id_e_o_mesmo_do_front(self):
        # `utils/listaInclusos.js::novoId` → 'i' + 7 caracteres [a-z0-9].
        for _ in range(20):
            self.assertRegex(novo_id(), r'^i[a-z0-9]{7}$')

    def test_so_as_listas_entram_na_regra(self):
        """A experiência, seguros e extras são texto corrido: não têm item, e
        não há o que identificar."""
        self.assertEqual(CAMPOS_DE_LISTA, ('info_included', 'info_not_included', 'info_optionals'))
