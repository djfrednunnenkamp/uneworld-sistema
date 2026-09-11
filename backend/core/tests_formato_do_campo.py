"""O formato de cada campo de texto do documento — aplicado no servidor, que é
onde ele vale para as duas portas (a tela da agência e a página do link)."""
from django.test import TestCase

from config_api.models import CustomDocField, CustomDocType
from core.formatoDoCampo import (aplicar_formato, formato_do_campo,
                                 serve_no_padrao, tamanho_do_padrao)
from passengers.serializers import _com_o_formato_do_tipo


class AplicarFormatoTest(TestCase):
    def test_numero_de_passaporte(self):
        r = dict(charset='alfanumerico', permite_espaco=False, caixa='upper')
        self.assertEqual(aplicar_formato('ab 123 456', **r), 'AB123456')
        self.assertEqual(aplicar_formato('ab-123.456', **r), 'AB123456')

    def test_colar_um_rg_pontuado_num_campo_de_digitos(self):
        """Limpar, e não recusar: o que se perde é pontuação que o campo disse
        não querer."""
        self.assertEqual(aplicar_formato('12.345.678-9', charset='numeros', permite_espaco=False), '123456789')

    def test_letra_com_acento_continua_sendo_letra(self):
        self.assertEqual(aplicar_formato('José da Silva', charset='letras'), 'José da Silva')
        self.assertEqual(aplicar_formato('Ñuñoa', charset='letras'), 'Ñuñoa')
        self.assertEqual(aplicar_formato('José 1º', charset='letras'), 'José')

    def test_o_padrao_nao_mexe_em_nada(self):
        """Campo sem regra tem de continuar aceitando o que sempre aceitou."""
        texto = 'Rua 7 de Setembro, 123 — apto 4/B'
        self.assertEqual(aplicar_formato(texto), texto)
        self.assertEqual(aplicar_formato(None), '')

    def test_ao_gravar_o_servidor_apara_as_pontas(self):
        """Enquanto se digita o espaço do fim é de quem digita; ao gravar, não."""
        self.assertEqual(aplicar_formato('  José   da Silva  ', charset='letras'), 'José da Silva')


class FormatoNoDocumentoTest(TestCase):
    """O serializer do documento é por onde passam as DUAS portas."""

    def setUp(self):
        tipo = CustomDocType.objects.create(key='zzdoc', label='ZZ Documento')
        CustomDocField.objects.create(doc_type=tipo, key='doc_number', label='Número',
                                      field_type='text', charset='alfanumerico',
                                      allow_spaces=False, text_case='upper')

    def test_o_que_chega_pela_api_e_gravado_no_formato_do_tipo(self):
        attrs = _com_o_formato_do_tipo({'doc_type': 'zzdoc', 'doc_number': 'ab 123-456'})
        self.assertEqual(attrs['doc_number'], 'AB123456')

    def test_campo_de_outro_tipo_nao_e_tocado(self):
        attrs = _com_o_formato_do_tipo({'doc_type': 'outro_qualquer', 'doc_number': 'ab 123-456'})
        self.assertEqual(attrs['doc_number'], 'ab 123-456')

    def test_campo_que_nao_e_de_texto_nao_tem_formato(self):
        """Data, lista e país já têm a forma deles."""
        tipo = CustomDocType.objects.get(key='zzdoc')
        CustomDocField.objects.create(doc_type=tipo, key='issued_by', label='Emissor',
                                      field_type='country', charset='numeros', text_case='upper')
        attrs = _com_o_formato_do_tipo({'doc_type': 'zzdoc', 'issued_by': 'Brasil'})
        self.assertEqual(attrs['issued_by'], 'Brasil')

    def test_a_regra_do_campo_sai_do_cadastro(self):
        campo = CustomDocField.objects.get(key='doc_number')
        self.assertEqual(formato_do_campo(campo),
                         {'charset': 'alfanumerico', 'permite_espaco': False, 'caixa': 'upper'})


class DesenhoDoCampoTest(TestCase):
    """"Dois números, um espaço (ou nada), depois só número" — o desenho."""

    RG = [{'tipo': 'digito', 'min': 2, 'max': 2},
          {'tipo': 'espaco', 'min': 0, 'max': 1},
          {'tipo': 'digito', 'min': 1, 'max': 'livre'}]

    def test_aceita_o_que_tem_a_forma(self):
        for bom in ('12 345', '12345', '12 3', '129999999'):
            self.assertTrue(serve_no_padrao(bom, self.RG), bom)

    def test_recusa_o_que_nao_tem(self):
        for ruim in ('1 2345', 'ab 123', '12  345', '12', '12 34a'):
            self.assertFalse(serve_no_padrao(ruim, self.RG), ruim)

    def test_campo_vazio_nao_e_problema_do_desenho(self):
        """Quem cobra preenchimento é o "Obrigatório"."""
        self.assertTrue(serve_no_padrao('', self.RG))
        self.assertTrue(serve_no_padrao(None, self.RG))
        self.assertTrue(serve_no_padrao('qualquer coisa', []))

    def test_o_teto_sai_do_desenho_quando_ele_fecha(self):
        self.assertIsNone(tamanho_do_padrao(self.RG), 'com "o resto" não há teto')
        self.assertEqual(tamanho_do_padrao(
            [{'tipo': 'letra', 'min': 2, 'max': 2}, {'tipo': 'digito', 'min': 6, 'max': 6}]), 8)

    def test_desenho_torto_nao_derruba_a_gravacao(self):
        """JSON do banco pode vir com lixo; isso não pode virar erro 500."""
        self.assertTrue(serve_no_padrao('x', [None, 'oi', {}]) in (True, False))


class DesenhoNoDocumentoTest(TestCase):
    """O desenho é cobrado ao GRAVAR, pelas duas portas."""

    def setUp(self):
        tipo = CustomDocType.objects.create(key='zzdoc2', label='ZZ Documento 2')
        CustomDocField.objects.create(
            doc_type=tipo, key='doc_number', label='Número', field_type='text',
            pattern=[{'tipo': 'letra', 'min': 2, 'max': 2}, {'tipo': 'digito', 'min': 6, 'max': 6}],
            text_case='upper')

    def test_o_que_cabe_no_desenho_passa(self):
        attrs = _com_o_formato_do_tipo({'doc_type': 'zzdoc2', 'doc_number': 'ab123456'})
        self.assertEqual(attrs['doc_number'], 'AB123456')

    def test_o_que_nao_cabe_e_RECUSADO(self):
        """O teto corta; o desenho RECUSA. Cortar aqui seria gravar um documento
        errado calado."""
        from rest_framework.serializers import ValidationError
        with self.assertRaises(ValidationError) as e:
            _com_o_formato_do_tipo({'doc_type': 'zzdoc2', 'doc_number': 'A123456'})
        self.assertIn('doc_number', e.exception.detail)

    def test_o_teto_do_desenho_corta_o_excesso(self):
        attrs = _com_o_formato_do_tipo({'doc_type': 'zzdoc2', 'doc_number': 'ab1234567890'})
        self.assertEqual(attrs['doc_number'], 'AB123456', 'oito é o que o desenho permite')
