"""O formato de cada campo de texto do documento — aplicado no servidor, que é
onde ele vale para as duas portas (a tela da agência e a página do link)."""
from django.test import TestCase

from config_api.models import CustomDocField, CustomDocType
from core.formatoDoCampo import aplicar_formato, formato_do_campo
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
