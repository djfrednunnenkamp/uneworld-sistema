"""A cor escolhida no texto tem de chegar ao banco — e só ela.

O `style` era descartado inteiro pelo bleach: quem pintava um trecho de
vermelho ou passava o marca-texto via a cor sumir ao salvar. Agora ele passa
filtrado; estes testes são o limite do que "passa".
"""
from django.test import SimpleTestCase

from core.sanitize import sanitize_html


class EstiloDoTextoTest(SimpleTestCase):
    def test_cor_do_texto_sobrevive(self):
        limpo = sanitize_html('<p><span style="color:#b91c1c">alerta</span></p>')
        self.assertIn('color: #b91c1c', limpo)
        self.assertIn('alerta', limpo)

    def test_marca_texto_sobrevive(self):
        limpo = sanitize_html('<span style="background-color: rgb(254, 240, 138)">grifado</span>')
        self.assertIn('background-color: rgb(254, 240, 138)', limpo)

    def test_tag_mark_e_permitida(self):
        self.assertEqual(sanitize_html('<mark>grifado</mark>'), '<mark>grifado</mark>')

    def test_tamanho_e_familia_da_fonte_sobrevivem(self):
        limpo = sanitize_html('<span style="font-size: 14px; font-family: Arial, sans-serif">a</span>')
        self.assertIn('font-size: 14px', limpo)
        self.assertIn('font-family: Arial, sans-serif', limpo)

    def test_tamanho_estranho_nao_passa(self):
        for perigo in ('calc(10px + 2px)', 'var(--x)', '10', 'url(x)', '999999px'):
            limpo = sanitize_html(f'<span style="font-size: {perigo}">a</span>')
            self.assertNotIn(perigo, limpo, perigo)

    def test_familia_com_url_nao_passa(self):
        limpo = sanitize_html('<span style="font-family: url(http://fora/f.woff)">a</span>')
        self.assertNotIn('url(', limpo)

    def test_propriedade_fora_da_lista_cai(self):
        # Posicionar/esconder elemento é sequestro de tela, não formatação.
        limpo = sanitize_html('<span style="color:red;position:fixed;top:0;opacity:0">z</span>')
        self.assertIn('color: red', limpo)
        for proibido in ('position', 'top', 'opacity'):
            self.assertNotIn(proibido, limpo)

    def test_valor_com_url_cai(self):
        for perigo in (
            '<p style="background-color:url(javascript:alert(1))">x</p>',
            '<span style="background:url(http://fora/a.png)">y</span>',
            '<span style="behavior:url(#default#time2)">w</span>',
            '<span style="color:expression(alert(1))">e</span>',
        ):
            limpo = sanitize_html(perigo)
            self.assertNotIn('url(', limpo)
            self.assertNotIn('expression', limpo)

    def test_script_e_handler_continuam_barrados(self):
        limpo = sanitize_html('<script>alert(1)</script><p onclick="mau()">ok</p>')
        self.assertNotIn('<script', limpo)
        self.assertNotIn('onclick', limpo)
