"""ENDIREITAR O DOCUMENTO — a conta dos quatro cantos.

O teste desenha um documento INCLINADO dentro de uma foto e confere que, depois
de endireitado, ele volta a ser um retângulo cheio: é a prova que interessa
("dá para ler tudo"), e não os oito números da homografia.
"""
import io

from django.test import SimpleTestCase
from PIL import Image

from core.perspectiva import (coeficientes, e_inteiro, endireitar, em_pixels,
                              tamanho_da_saida)

CANTOS_INTEIROS = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]


class ContaDaPerspectivaTest(SimpleTestCase):
    def test_sem_inclinacao_a_conta_e_a_identidade(self):
        c = coeficientes([(0, 0), (100, 0), (100, 50), (0, 50)],
                         [(0, 0), (100, 0), (100, 50), (0, 50)])
        self.assertAlmostEqual(c[0], 1, places=6)
        self.assertAlmostEqual(c[4], 1, places=6)
        for i in (1, 2, 3, 5, 6, 7):
            self.assertAlmostEqual(c[i], 0, places=6)

    def test_quatro_pontos_na_mesma_linha_nao_tem_solucao(self):
        """E não ter solução é uma resposta — melhor que um borrão."""
        self.assertIsNone(coeficientes([(0, 0), (10, 0), (20, 0), (30, 0)],
                                       [(0, 0), (10, 0), (20, 0), (30, 0)]))

    def test_o_tamanho_da_saida_fica_com_o_MAIOR_lado_de_cada_par(self):
        """O documento inclinado aparece com dois comprimentos por lado (o de
        cima e o de baixo). Fica-se com o maior: encolher para o menor jogaria
        fora resolução justamente da metade que está mais perto da câmera."""
        # de cima 100, de baixo 120 → 120; esquerda 50, direita ~54 → 54
        largura, altura = tamanho_da_saida([(0, 0), (100, 0), (120, 50), (0, 50)])
        self.assertEqual(largura, 120)
        self.assertEqual(altura, 54)

    def test_ponto_quase_colinear_nao_pede_uma_imagem_gigante(self):
        largura, altura = tamanho_da_saida([(0, 0), (50000, 0), (50000, 10), (0, 10)], teto=6000)
        self.assertLessEqual(max(largura, altura), 6000)

    def test_cantos_nos_cantos_e_o_mesmo_que_nada(self):
        self.assertTrue(e_inteiro(CANTOS_INTEIROS))
        self.assertTrue(e_inteiro(None))
        self.assertFalse(e_inteiro([(0.1, 0.05), (0.9, 0.0), (1.0, 0.95), (0.05, 1.0)]))

    def test_em_pixels(self):
        self.assertEqual(em_pixels([(0.5, 0.25)], 200, 400), [(100.0, 100.0)])


class EndireitarDeVerdadeTest(SimpleTestCase):
    def test_um_documento_INCLINADO_volta_a_ser_retangulo(self):
        """A prova que interessa: o documento ocupa a imagem inteira depois."""
        foto = Image.new('RGB', (400, 400), (20, 20, 20))       # fundo escuro (a mesa)
        # um "documento" claro, inclinado
        cantos_px = [(60, 40), (350, 90), (320, 330), (30, 270)]
        from PIL import ImageDraw
        ImageDraw.Draw(foto).polygon(cantos_px, fill=(240, 240, 235))
        cantos = [(x / 400, y / 400) for x, y in cantos_px]

        reta = endireitar(foto, cantos)
        # Os quatro cantos da imagem corrigida têm de ser o documento (claro),
        # e não a mesa (escura): é isso que "ficou chapado" quer dizer.
        for ponto in ((3, 3), (reta.width - 4, 3), (3, reta.height - 4), (reta.width - 4, reta.height - 4)):
            self.assertGreater(reta.getpixel(ponto)[0], 150, f'canto {ponto} ainda é mesa')
        # E o tamanho é o do documento, não o da foto inteira.
        self.assertLess(reta.width, 400)

    def test_cantos_impossiveis_devolvem_a_foto_como_estava(self):
        foto = Image.new('RGB', (100, 80), (200, 200, 200))
        igual = endireitar(foto, [(0, 0), (0.5, 0), (1, 0), (0.5, 0)])
        self.assertEqual(igual.size, (100, 80))


class CantosNoRecorteTest(SimpleTestCase):
    """Os quatro pontos entram no mesmo campo do corte, e seguem o mesmo trato:
    guardados como fração, aplicados na hora de servir, arquivo intacto."""

    CANTOS = {'cantos': [[0.1, 0.05], [0.9, 0.0], [1.0, 0.95], [0.05, 1.0]]}

    def test_a_forma_de_cantos_e_reconhecida_e_limpa(self):
        from core.recorte import normalizar
        r = normalizar(self.CANTOS)
        self.assertEqual(len(r['cantos']), 4)
        self.assertEqual(r['cantos'][0], [0.1, 0.05])

    def test_ponto_fora_da_foto_e_APARADO_e_nao_recusado(self):
        """Quem marca o canto de um documento que sai da foto arrasta para fora
        de propósito — recusar tudo perderia o trabalho da pessoa."""
        from core.recorte import normalizar
        r = normalizar({'cantos': [[-0.5, 0.1], [1.9, 0], [1, 1], [0, 1]]})
        self.assertEqual(r['cantos'][0], [0.0, 0.1], 'o que saiu pela esquerda encosta na borda')
        self.assertEqual(r['cantos'][1], [1.0, 0.0], 'e o que saiu pela direita, também')

    def test_lixo_no_lugar_dos_pontos_vira_sem_recorte(self):
        from core.recorte import normalizar
        for ruim in ({'cantos': 'nada'}, {'cantos': [[0, 0]]}, {'cantos': [[0, 0], [1, 0], [1, 1], 'x']}):
            self.assertEqual(normalizar(ruim), {})

    def test_cantos_nos_cantos_nao_sao_guardados(self):
        from core.recorte import normalizar
        self.assertEqual(normalizar({'cantos': [[0, 0], [1, 0], [1, 1], [0, 1]]}), {})

    def test_uma_face_com_cantos_e_a_outra_com_moldura(self):
        """É o caso comum: a frente saiu torta na mesa, o verso saiu reto."""
        from core.recorte import normalizar, por_lado
        r = normalizar({'frente': self.CANTOS, 'verso': {'x': 0, 'y': 0, 'w': 0.5, 'h': 1}})
        self.assertIn('cantos', por_lado(r)['frente'])
        self.assertEqual(por_lado(r)['verso']['w'], 0.5)

    def test_a_marca_do_endereco_muda_com_os_cantos(self):
        from core.recorte import marca
        outro = {'cantos': [[0.2, 0.05], [0.9, 0.0], [1.0, 0.95], [0.05, 1.0]]}
        self.assertNotEqual(marca(self.CANTOS), marca(outro))

    def test_servir_aplica_a_correcao(self):
        from core.recorte import normalizar, recortar_bytes
        foto = Image.new('RGB', (400, 400), (20, 20, 20))
        from PIL import ImageDraw
        ImageDraw.Draw(foto).polygon([(60, 40), (350, 90), (320, 330), (30, 270)], fill=(240, 240, 235))
        buf = io.BytesIO(); foto.save(buf, format='PNG')
        saida = recortar_bytes(buf.getvalue(), normalizar(
            {'cantos': [[60 / 400, 40 / 400], [350 / 400, 90 / 400], [320 / 400, 330 / 400], [30 / 400, 270 / 400]]}))
        reta = Image.open(io.BytesIO(saida)); reta.load()
        self.assertLess(reta.width, 400, 'o que sai é o documento, não a foto inteira')
        self.assertGreater(reta.getpixel((3, 3))[0], 150, 'o canto tem de ser documento, não mesa')


class VoltarAtrasTest(SimpleTestCase):
    """DESFAZER TEM DE DEVOLVER O ARQUIVO COMO ELE ERA — byte a byte.

    É a promessa que sustenta a ideia toda: os quatro cantos (como o corte) são
    METADADO, e a foto original nunca sai do disco. Se um dia alguém "otimizar"
    isso gravando a imagem endireitada por cima, este teste cai — e é para cair.
    """

    def test_apagar_os_cantos_devolve_a_foto_original(self):
        from core.recorte import normalizar, recortar_bytes
        foto = Image.new('RGB', (300, 200), (30, 30, 30))
        from PIL import ImageDraw
        ImageDraw.Draw(foto).polygon([(40, 30), (260, 60), (240, 170), (30, 140)], fill=(240, 240, 230))
        buf = io.BytesIO(); foto.save(buf, format='PNG')
        original = buf.getvalue()

        cantos = normalizar({'cantos': [[0.13, 0.15], [0.86, 0.3], [0.8, 0.85], [0.1, 0.7]]})
        endireitada = recortar_bytes(original, cantos)
        self.assertNotEqual(endireitada, original, 'com os cantos, sai a imagem corrigida')

        # E sem eles — que é o que "desfazer" grava — volta o arquivo de sempre.
        self.assertEqual(recortar_bytes(original, {}), original)
        self.assertEqual(recortar_bytes(original, normalizar(None)), original)

    def test_desfazer_um_lado_so_mantem_o_outro(self):
        """Endireitei a frente e o verso, me arrependi da frente: o verso fica."""
        from core.recorte import normalizar, por_lado
        dois = normalizar({'frente': {'cantos': [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]},
                           'verso': {'x': 0, 'y': 0, 'w': 0.6, 'h': 1}})
        sem_a_frente = normalizar({'frente': {}, 'verso': por_lado(dois)['verso']})
        self.assertNotIn('frente', sem_a_frente)
        self.assertEqual(sem_a_frente['verso']['w'], 0.6)
