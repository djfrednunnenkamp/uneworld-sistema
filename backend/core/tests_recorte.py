"""O RECORTE É UM RETÂNGULO GUARDADO — e o arquivo continua inteiro.

Pedido do Fred (24/09/2026): "cortar a foto não pode ser destrutivo: o sistema
guarda a imagem grande e faz o corte na hora de expor". O que estes testes
guardam é exatamente isso — e as bordas onde a ideia quebraria em silêncio.
"""
import io

from django.test import TestCase
from PIL import Image

from core.recorte import (INTEIRO, caminho_do_recorte, e_inteiro, em_pixels,
                          girar_recorte, marca, normalizar, recortar_bytes)


def _imagem(largura=400, altura=200, cor=(10, 20, 30)):
    img = Image.new('RGB', (largura, altura), cor)
    # Uma marca vermelha no canto superior esquerdo, para saber o que sobrou.
    for x in range(0, 40):
        for y in range(0, 20):
            img.putpixel((x, y), (255, 0, 0))
    saida = io.BytesIO()
    img.save(saida, format='JPEG', quality=95)
    return saida.getvalue()


class NormalizarTest(TestCase):
    def test_a_imagem_inteira_nao_e_recorte(self):
        self.assertEqual(normalizar(INTEIRO), {})
        self.assertEqual(normalizar({}), {})
        self.assertEqual(normalizar(None), {})

    def test_o_que_nao_faz_sentido_vira_sem_recorte(self):
        """Lixo vindo do front não pode virar um `crop` que estoura no meio de
        servir a prévia — o documento sumiria da tela de quem só queria olhá-lo."""
        for ruim in ('texto', 42, [], {'x': 'a', 'y': 0, 'w': 1, 'h': 1},
                     {'x': float('nan'), 'y': 0, 'w': .5, 'h': .5}):
            self.assertEqual(normalizar(ruim), {}, ruim)

    def test_nao_sai_da_imagem(self):
        r = normalizar({'x': 0.8, 'y': 0.9, 'w': 0.9, 'h': 0.9})
        self.assertLessEqual(r['x'] + r['w'], 1.0001)
        self.assertLessEqual(r['y'] + r['h'], 1.0001)

    def test_recorte_minusculo_vira_o_minimo(self):
        r = normalizar({'x': 0.1, 'y': 0.1, 'w': 0.0001, 'h': 0.0001})
        self.assertGreaterEqual(r['w'], 0.05)
        self.assertGreaterEqual(r['h'], 0.05)

    def test_e_inteiro_aceita_o_arredondamento(self):
        self.assertTrue(e_inteiro({'x': 0.0005, 'y': 0, 'w': 0.9995, 'h': 1}))
        self.assertFalse(e_inteiro({'x': 0.1, 'y': 0, 'w': 0.8, 'h': 1}))


class MarcaTest(TestCase):
    def test_a_marca_muda_com_o_retangulo(self):
        """Sem isso, cortar a foto não mudaria o endereço da prévia e o
        navegador seguiria mostrando o enquadramento velho."""
        a = marca({'x': 0.1, 'y': 0.1, 'w': 0.5, 'h': 0.5})
        b = marca({'x': 0.2, 'y': 0.1, 'w': 0.5, 'h': 0.5})
        self.assertTrue(a and b and a != b)

    def test_sem_recorte_nao_ha_marca(self):
        self.assertEqual(marca({}), '')
        self.assertEqual(marca(INTEIRO), '')

    def test_o_mesmo_retangulo_da_a_mesma_marca(self):
        # É o que faz voltar a um enquadramento anterior reaproveitar o arquivo
        # que já existe, em vez de cortar tudo de novo.
        r = {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}
        self.assertEqual(marca(r), marca(dict(r)))
        self.assertEqual(caminho_do_recorte('a/b.jpg', r), caminho_do_recorte('a/b.jpg', dict(r)))

    def test_arquivos_diferentes_nao_se_misturam(self):
        r = {'x': 0.25, 'y': 0.25, 'w': 0.5, 'h': 0.5}
        self.assertNotEqual(caminho_do_recorte('a/b.jpg', r), caminho_do_recorte('a/c.jpg', r))

    def test_o_recorte_guarda_a_extensao_de_origem(self):
        # O arquivo cortado também é o que sai no DOWNLOAD, com o nome do
        # documento: um WebP chamado .jpg seria um problema chato de achar.
        self.assertTrue(caminho_do_recorte('a/b.png', {'x': .1, 'y': .1, 'w': .5, 'h': .5}).endswith('.png'))


class GirarRecorteTest(TestCase):
    """O retângulo acompanha o giro do ARQUIVO — senão o corte passa a pegar
    outro pedaço da foto, e ninguém liga uma coisa à outra."""

    def setUp(self):
        # Um recorte no canto superior esquerdo, fácil de seguir com os olhos.
        self.r = {'x': 0.0, 'y': 0.0, 'w': 0.25, 'h': 0.5}

    def test_90_leva_o_canto_de_cima_para_a_direita(self):
        self.assertEqual(girar_recorte(self.r, graus=90),
                         {'x': 0.5, 'y': 0.0, 'w': 0.5, 'h': 0.25})

    def test_180_vai_para_o_canto_oposto(self):
        self.assertEqual(girar_recorte(self.r, graus=180),
                         {'x': 0.75, 'y': 0.5, 'w': 0.25, 'h': 0.5})

    def test_270_leva_para_baixo_a_esquerda(self):
        self.assertEqual(girar_recorte(self.r, graus=270),
                         {'x': 0.0, 'y': 0.75, 'w': 0.5, 'h': 0.25})

    def test_quatro_noventas_voltam_ao_lugar(self):
        r = self.r
        for _ in range(4):
            r = girar_recorte(r, graus=90)
        self.assertEqual(r, normalizar(self.r))

    def test_espelho_horizontal_troca_os_lados(self):
        self.assertEqual(girar_recorte(self.r, espelho='horizontal'),
                         {'x': 0.75, 'y': 0.0, 'w': 0.25, 'h': 0.5})

    def test_espelha_antes_de_girar(self):
        """A ordem é a de `core.rotacao.girar_arquivo`. Invertê-la daria outro
        retângulo — e o corte cairia no lugar errado justamente quando os dois
        vêm juntos, que é o caso da foto da câmera frontal deitada."""
        self.assertEqual(girar_recorte(self.r, graus=90, espelho='horizontal'),
                         {'x': 0.5, 'y': 0.75, 'w': 0.5, 'h': 0.25})

    def test_sem_recorte_continua_sem(self):
        self.assertEqual(girar_recorte({}, graus=90), {})


class RecortarBytesTest(TestCase):
    def test_corta_o_pedaco_pedido(self):
        bruto = _imagem(400, 200)
        cortado = recortar_bytes(bruto, {'x': 0.0, 'y': 0.0, 'w': 0.1, 'h': 0.1})
        img = Image.open(io.BytesIO(cortado))
        self.assertEqual(img.size, (40, 20))
        # O pedaço escolhido é o da marca vermelha.
        self.assertGreater(img.convert('RGB').getpixel((5, 5))[0], 200)

    def test_sem_recorte_devolve_os_MESMOS_bytes(self):
        """Nada de reescrever o arquivo por nada: um JPEG reencodado a cada
        pedido perderia qualidade e trabalho de CPU sem ninguém ter cortado."""
        bruto = _imagem()
        self.assertIs(recortar_bytes(bruto, {}), bruto)
        self.assertIs(recortar_bytes(bruto, INTEIRO), bruto)

    def test_o_formato_nao_muda(self):
        png = io.BytesIO()
        Image.new('RGB', (100, 100), (1, 2, 3)).save(png, format='PNG')
        cortado = recortar_bytes(png.getvalue(), {'x': .1, 'y': .1, 'w': .5, 'h': .5})
        self.assertEqual(Image.open(io.BytesIO(cortado)).format, 'PNG')

    def test_em_pixels_nunca_devolve_caixa_vazia(self):
        esq, topo, dir_, base = em_pixels({'x': 0.999, 'y': 0.999, 'w': 0.05, 'h': 0.05}, 10, 10)
        self.assertLess(esq, dir_)
        self.assertLess(topo, base)
