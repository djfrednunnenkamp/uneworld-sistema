"""UM RETÂNGULO POR LADO — o recorte de um documento de duas faces.

Pedido do Fred (25/09/2026): *"quando o documento tem dois lados, preciso de
uma abinha para cortar o da frente e o de trás"*. As duas faces vivem num
arquivo só, empilhadas, e uma moldura sobre a imagem inteira obrigava a
escolher qual das duas enquadrar.
"""
import io

from django.test import TestCase
from PIL import Image

from core.recorte import (LADOS, e_inteiro, marca, normalizar, por_lado,
                          recortar_bytes)

METADE = {'x': 0.0, 'y': 0.0, 'w': 0.5, 'h': 1.0}


def imagem_empilhada(largura=200, alto_frente=100, emenda=6, alto_verso=80):
    """Uma frente vermelha, a emenda branca e um verso azul."""
    total = alto_frente + emenda + alto_verso
    img = Image.new('RGB', (largura, total), (255, 255, 255))
    img.paste(Image.new('RGB', (largura, alto_frente), (220, 30, 30)), (0, 0))
    img.paste(Image.new('RGB', (largura, alto_verso), (30, 60, 220)), (0, alto_frente + emenda))
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue(), alto_frente + emenda // 2


class FormaDoRecorteTest(TestCase):
    def test_a_forma_antiga_continua_valendo(self):
        self.assertEqual(normalizar({'x': 0, 'y': 0, 'w': 0.5, 'h': 1}), METADE)

    def test_um_retangulo_por_lado(self):
        r = normalizar({'frente': METADE, 'verso': {'x': 0.5, 'y': 0, 'w': 0.5, 'h': 1}})
        self.assertEqual(set(r), set(LADOS))
        self.assertEqual(r['frente'], METADE)

    def test_lado_inteiro_nao_e_guardado(self):
        """Guardar "a imagem toda" é guardar nada — e faria o arquivo cortado
        existir por nada."""
        r = normalizar({'frente': METADE, 'verso': {'x': 0, 'y': 0, 'w': 1, 'h': 1}})
        self.assertEqual(set(r), {'frente'})

    def test_os_dois_lados_inteiros_e_o_mesmo_que_sem_recorte(self):
        r = normalizar({'frente': {'x': 0, 'y': 0, 'w': 1, 'h': 1}, 'verso': None})
        self.assertEqual(r, {})
        self.assertTrue(e_inteiro({'frente': {'x': 0, 'y': 0, 'w': 1, 'h': 1}}))

    def test_lixo_no_lado_vira_lado_sem_recorte(self):
        self.assertEqual(normalizar({'frente': 'nada disso', 'verso': METADE}), {'verso': METADE})

    def test_a_marca_muda_quando_um_lado_muda(self):
        """Sem isso, cortar só o verso não mudaria o endereço da prévia e o
        navegador continuaria mostrando o enquadramento velho."""
        a = marca(normalizar({'frente': METADE}))
        b = marca(normalizar({'frente': METADE, 'verso': METADE}))
        self.assertTrue(a and b and a != b)

    def test_por_lado_reconhece_as_duas_formas(self):
        self.assertIsNone(por_lado(METADE))
        self.assertEqual(set(por_lado({'frente': METADE})), {'frente'})


class CortarAsDuasFacesTest(TestCase):
    def cortada(self, recorte, divisao):
        bruto, _ = imagem_empilhada()
        saida = recortar_bytes(bruto, normalizar(recorte), divisao=divisao)
        img = Image.open(io.BytesIO(saida)); img.load()
        return img

    def test_cada_face_e_cortada_pela_moldura_dela(self):
        _, divisao = imagem_empilhada()
        img = self.cortada({'frente': METADE, 'verso': METADE}, divisao)
        # Cada lado ficou com metade da largura; empilhadas, a largura é essa.
        self.assertEqual(img.width, 100)
        # E o resultado continua sendo UM documento com as duas faces.
        self.assertEqual(img.getpixel((50, 5))[0], 220, 'o topo tem de ser a frente')
        self.assertEqual(img.getpixel((50, img.height - 5))[2], 220, 'o pé tem de ser o verso')

    def test_cortar_so_a_frente_deixa_o_verso_inteiro(self):
        _, divisao = imagem_empilhada()
        img = self.cortada({'frente': {'x': 0, 'y': 0, 'w': 1, 'h': 0.5}}, divisao)
        # A frente perdeu metade da altura; o verso veio como estava.
        self.assertLess(img.height, 186)
        self.assertEqual(img.width, 200)

    def test_sem_saber_onde_e_a_emenda_a_foto_sai_INTEIRA(self):
        """Cortar no lugar errado é pior que não cortar."""
        bruto, _ = imagem_empilhada()
        self.assertEqual(recortar_bytes(bruto, normalizar({'frente': METADE}), divisao=None), bruto)

    def test_documento_de_um_lado_so_segue_como_sempre(self):
        bruto, _ = imagem_empilhada()
        img = Image.open(io.BytesIO(recortar_bytes(bruto, normalizar(METADE))))
        self.assertEqual(img.width, 100)
        self.assertEqual(img.height, 186)
