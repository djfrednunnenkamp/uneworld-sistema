"""As duas regras dos modelos de pagamento: a quem servem, e quem os segue."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from core.modelosDePagamento import aplicar_modelo, plano_serve, segue_o_modelo


def modelo(kinds=None, origins=None):
    return SimpleNamespace(product_kinds=kinds or [], product_origins=origins or [])


class QuemServeTest(SimpleTestCase):
    def test_sem_classificacao_serve_a_todos(self):
        """É o padrão — e é o que mantém funcionando os modelos que já existiam
        antes de a classificação existir."""
        for kind in ('proprio', 'bloqueios', 'saidas_regulares'):
            for origem in ('uneworld', 'parceiros'):
                self.assertTrue(plano_serve(modelo(), kind, origem))

    def test_classificado_serve_so_ao_que_diz(self):
        m = modelo(kinds=['bloqueios'], origins=['parceiros'])
        self.assertTrue(plano_serve(m, 'bloqueios', 'parceiros'))
        self.assertFalse(plano_serve(m, 'proprio', 'parceiros'))
        self.assertFalse(plano_serve(m, 'bloqueios', 'uneworld'))

    def test_as_duas_listas_sao_independentes(self):
        """Só a modalidade preenchida = qualquer origem daquela modalidade."""
        m = modelo(kinds=['proprio', 'saidas_regulares'])
        self.assertTrue(plano_serve(m, 'proprio', 'parceiros'))
        self.assertTrue(plano_serve(m, 'saidas_regulares', 'uneworld'))
        self.assertFalse(plano_serve(m, 'bloqueios', 'uneworld'))


class QuemSegueTest(SimpleTestCase):
    def test_copia_do_modelo_segue(self):
        self.assertTrue(segue_o_modelo({'_cfgId': 7}, 7))
        self.assertTrue(segue_o_modelo({'_cfgId': 7, '_vinculado': True}, 7))

    def test_editada_no_roteiro_para_de_seguir(self):
        self.assertFalse(segue_o_modelo({'_cfgId': 7, '_vinculado': False}, 7))

    def test_de_outro_modelo_ou_do_roteiro_nao_segue(self):
        self.assertFalse(segue_o_modelo({'_cfgId': 8}, 7))
        self.assertFalse(segue_o_modelo({'name': 'só deste roteiro'}, 7))
        self.assertFalse(segue_o_modelo('não é dicionário', 7))

    def test_aplicar_guarda_o_que_e_do_roteiro(self):
        """Arredondamento é do roteiro e `_uid` é a identidade da linha: o modelo
        não manda neles."""
        item = {'_cfgId': 7, '_uid': 'abc', 'name': 'velho', 'installments_count': 4,
                'down_payment_rounding': 5.0, 'installment_rounding': 10.0, '_vinculado': False}
        foto = {'_cfgId': 7, 'name': 'novo', 'installments_count': 10,
                'down_payment_rounding': 0.01, 'installment_rounding': 0.01}
        novo = aplicar_modelo(item, foto)
        self.assertEqual(novo['name'], 'novo')
        self.assertEqual(novo['installments_count'], 10)
        self.assertEqual(novo['_uid'], 'abc')
        self.assertEqual(novo['down_payment_rounding'], 5.0)
        self.assertEqual(novo['installment_rounding'], 10.0)
        self.assertIs(novo['_vinculado'], True)
