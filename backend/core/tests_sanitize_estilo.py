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

    def test_alinhamento_sobrevive(self):
        # Centralizar um parágrafo é `text-align` — sem isto o texto voltava
        # para a esquerda ao salvar, e ninguém ligava uma coisa à outra.
        for valor in ('left', 'center', 'right', 'justify'):
            limpo = sanitize_html(f'<p style="text-align: {valor}">x</p>')
            self.assertIn(f'text-align: {valor}', limpo)

    def test_recuo_sobrevive(self):
        limpo = sanitize_html('<p style="margin-left: 40px">x</p>')
        self.assertIn('margin-left: 40px', limpo)

    def test_alinhamento_estranho_cai(self):
        # Allowlist dos dois lados: valor fora da lista não entra.
        for mau in ('url(x)', 'inherit; position: fixed', '-webkit-center'):
            limpo = sanitize_html(f'<p style="text-align: {mau}">x</p>')
            self.assertNotIn('text-align', limpo)

    def test_important_nao_come_o_fim_do_valor(self):
        # O `!important` sai por token. Tirando letra por letra, "center" virava
        # "cente" e "14pt" virava "14p" — os dois descartados sem aviso.
        self.assertIn('text-align: center', sanitize_html('<p style="text-align: center !important">x</p>'))
        self.assertIn('font-size: 14pt', sanitize_html('<span style="font-size: 14pt">x</span>'))
        self.assertIn('color: red', sanitize_html('<span style="color: red!important">x</span>'))

    def test_recuo_em_atalho_de_margem(self):
        # O navegador grava o recuo como atalho no <blockquote>.
        limpo = sanitize_html('<blockquote style="margin: 0 0 0 40px; border: none">x</blockquote>')
        self.assertIn('margin: 0 0 0 40px', limpo)
        self.assertNotIn('border', limpo)

    def test_margem_estranha_cai(self):
        for mau in ('auto', 'calc(100% - 2px)', '0 0 0 url(x)'):
            self.assertNotIn('margin', sanitize_html(f'<p style="margin: {mau}">x</p>'))


class MarcacaoDeDadosTest(SimpleTestCase):
    """Os `data-*` da nossa marcação SOBREVIVEM à limpeza.

    Eles não executam nada — quem os lê é o JavaScript do sistema —, mas são a
    identidade do que está escrito. Sem eles na allowlist, salvar o roteiro
    apagava em silêncio o id do item da lista (e com ele os trechos anexados no
    Roteiro Dia a Dia), a quantidade, a posição do item do template e as
    cláusulas presas ao opcional.
    """
    def test_a_lista_mantem_id_quantidade_posicao_template_e_clausulas(self):
        html = ('<ul><li data-id="i7" data-qtd="2" data-pos="rodape" data-tpl="1" '
                'data-cls="3,c_ab12">Almoço</li></ul>')
        self.assertEqual(sanitize_html(html), html)

    def test_o_trecho_anexado_do_dia_a_dia_mantem_o_vinculo(self):
        html = '<p>Vagas <span class="inc-link" data-inc="i7">limitadas</span>.</p>'
        self.assertEqual(sanitize_html(html), html)

    def test_atributo_de_dado_desconhecido_continua_saindo(self):
        # A lista é fechada: `data-*` novo entra aqui de propósito, não por acaso.
        self.assertEqual(sanitize_html('<p data-qualquer="1">oi</p>'), '<p>oi</p>')

    def test_a_limpeza_de_verdade_continua_valendo(self):
        sujo = '<p onclick="x()"><a href="javascript:alert(1)">t</a><script>x()</script></p>'
        limpo = sanitize_html(sujo)
        self.assertNotIn('onclick', limpo)
        self.assertNotIn('javascript:', limpo)
        self.assertNotIn('<script', limpo)
