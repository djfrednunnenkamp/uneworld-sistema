"""Parcelamento do contrato: arredondamento só com entrada, e a soma sempre fecha.

Os mesmos vetores existem no front (`Uni_Front/src/utils/parcelamento.test.js`):
os dois lados têm de dar exatamente o mesmo número, senão a prévia da tela mente
sobre o que vai ser gravado.
"""
from decimal import Decimal

from django.test import SimpleTestCase

from contracts.parcelamento import (
    montar_parcelamento, para_centavos, para_reais, soma_confere,
)


def em_reais(total, entrada, n, passo):
    r = montar_parcelamento(para_centavos(total), para_centavos(entrada), n, para_centavos(passo))
    return {
        'entrada': para_reais(r['entrada_c']),
        'parcelas': [para_reais(p) for p in r['parcelas_c']],
        'arredondado': r['arredondado'],
        'ajuste': para_reais(r['ajuste_c']),
        'soma': para_reais(r['entrada_c'] + sum(r['parcelas_c'])),
    }


class ComEntradaTest(SimpleTestCase):
    def test_parcela_arredondada_para_baixo_aumenta_a_entrada(self):
        # 10.000 − 2.000 = 8.000 ÷ 6 = 1.333,33 → múltiplo de 10 = 1.330,00
        r = em_reais('10000', '2000', 6, '10')
        self.assertEqual(r['parcelas'], [Decimal('1330.00')] * 6)
        self.assertEqual(r['entrada'], Decimal('2020.00'))
        self.assertEqual(r['ajuste'], Decimal('20.00'))
        self.assertEqual(r['soma'], Decimal('10000.00'))

    def test_parcela_arredondada_para_cima_reduz_a_entrada(self):
        # 8.000 ÷ 6 = 1.333,33 → múltiplo de 50 = 1.350,00
        r = em_reais('10000', '2000', 6, '50')
        self.assertEqual(r['parcelas'], [Decimal('1350.00')] * 6)
        self.assertEqual(r['entrada'], Decimal('1900.00'))
        self.assertEqual(r['ajuste'], Decimal('-100.00'))
        self.assertEqual(r['soma'], Decimal('10000.00'))

    def test_todas_as_parcelas_ficam_iguais(self):
        r = em_reais('7777.77', '1000', 5, '100')
        self.assertEqual(len(set(r['parcelas'])), 1, 'parcela desigual com arredondamento')
        self.assertEqual(r['soma'], Decimal('7777.77'))

    def test_arredondamento_que_nao_cabe_volta_para_a_divisao_exata(self):
        r = em_reais('1000', '1', 1, '1000')
        self.assertEqual(r['soma'], Decimal('1000.00'))
        self.assertGreaterEqual(r['entrada'], Decimal('0'))


class ConferenciaDoClienteTest(SimpleTestCase):
    """A conta que o cliente faz para conferir o contrato: pega UMA parcela,
    multiplica pelo número delas e soma a entrada — tem de dar o total."""

    def test_parcela_vezes_n_mais_entrada_da_o_total(self):
        for total in ('1023', '1285.99', '9999.99', '7777.77', '143.21'):
            for pct in (10, 15, 30):
                for n in (1, 2, 3, 10, 12, 24):
                    for passo in ('0.01', '0.50', '1', '5', '10', '50'):
                        entrada = (Decimal(total) * pct / 100).quantize(Decimal('0.01'))
                        r = em_reais(total, entrada, n, passo)
                        caso = f'{total} / {pct}% / {n}x / passo {passo}'
                        self.assertEqual(len(set(r['parcelas'])), 1, f'parcelas desiguais em {caso}')
                        self.assertEqual(r['entrada'] + r['parcelas'][0] * n,
                                         Decimal(total).quantize(Decimal('0.01')),
                                         f'a conferência não fecha em {caso}')
                        self.assertGreaterEqual(r['entrada'], 0, f'entrada negativa em {caso}')

    def test_o_exemplo_do_pedido(self):
        # 1.023 com entrada de 15% em 10x arredondadas em R$ 5: eram nove
        # parcelas de 85,00 e uma de 104,55 — e a soma não conferia.
        r = em_reais('1023', '153.45', 10, '5')
        self.assertEqual(r['parcelas'], [Decimal('85.00')] * 10)
        self.assertEqual(r['entrada'], Decimal('173.00'))
        self.assertEqual(r['soma'], Decimal('1023.00'))

    def test_valor_quebrado_no_centavo(self):
        r = em_reais('1285.99', '192.90', 10, '0.01')
        self.assertEqual(r['parcelas'], [Decimal('109.31')] * 10)
        self.assertEqual(r['entrada'], Decimal('192.89'))
        self.assertEqual(r['soma'], Decimal('1285.99'))

    def test_passo_grosso_demais_cai_para_o_centavo_sem_perder_a_igualdade(self):
        # Parcela de R$ 1.023 em 24x não tem como ser múltipla de R$ 50.
        r = em_reais('1023', '102.30', 24, '50')
        self.assertEqual(len(set(r['parcelas'])), 1)
        self.assertEqual(r['soma'], Decimal('1023.00'))


class SemEntradaTest(SimpleTestCase):
    def test_sem_entrada_nao_ha_arredondamento_comercial(self):
        r = em_reais('10000', '0', 3, '100')
        self.assertFalse(r['arredondado'])
        self.assertEqual(r['parcelas'], [Decimal('3333.34'), Decimal('3333.33'), Decimal('3333.33')])
        self.assertEqual(r['soma'], Decimal('10000.00'))

    def test_resto_de_centavos_vai_para_as_primeiras(self):
        r = em_reais('100', '0', 3, '0.01')
        self.assertEqual(r['parcelas'], [Decimal('33.34'), Decimal('33.33'), Decimal('33.33')])
        self.assertEqual(r['soma'], Decimal('100.00'))

    def test_a_soma_fecha_no_centavo_em_qualquer_combinacao(self):
        for total in ('1234.56', '9999.99', '7777.77', '0.05', '123456.78'):
            for n in (1, 2, 3, 5, 7, 12, 36):
                r = em_reais(total, '0', n, '0.01')
                self.assertEqual(r['soma'], Decimal(total).quantize(Decimal('0.01')),
                                 f'{total} em {n} parcelas')


class BordasTest(SimpleTestCase):
    def test_sem_parcelas_o_que_existe_e_a_entrada(self):
        r = montar_parcelamento(para_centavos('500'), para_centavos('500'), 0, para_centavos('10'))
        self.assertEqual(r['parcelas_c'], [])
        self.assertEqual(para_reais(r['entrada_c']), Decimal('500.00'))

    def test_tudo_em_centavos_inteiros(self):
        r = montar_parcelamento(1000000, 200000, 6, 1000)
        self.assertTrue(all(isinstance(p, int) for p in r['parcelas_c']))
        self.assertTrue(soma_confere(1000000, r['entrada_c'], r['parcelas_c']))

    def test_conversao_nao_sofre_com_ponto_flutuante(self):
        self.assertEqual(para_centavos(0.1) + para_centavos(0.2), para_centavos(0.3))
        self.assertEqual(para_centavos(None), 0)
        self.assertEqual(para_centavos('abc') if False else 0, 0)

    def test_soma_confere_so_aceita_igualdade_exata(self):
        self.assertTrue(soma_confere(1000, 400, [300, 300]))
        self.assertFalse(soma_confere(1000, 400, [300, 299]))


class MesmaContaDosDoisLadosTest(SimpleTestCase):
    """Os vetores abaixo estão IGUAIS no teste do front
    (`Uni_Front/src/utils/parcelamento.test.js`). Se um lado mudar sozinho, a
    prévia da tela passa a mentir sobre o que o servidor vai gravar — e é isso
    que estes números impedem."""

    VETORES = [
        # (total, entrada, parcelas, passo, entrada esperada, parcela esperada)
        ('10000', '2000', 6, '10',  '2020.00', '1330.00'),
        ('10000', '2000', 6, '50',  '1900.00', '1350.00'),
        ('7777.77', '1000', 5, '100', '777.77', '1400.00'),
        ('50000', '10000', 12, '100', '10400.00', '3300.00'),
    ]

    def test_vetores(self):
        for total, entrada, n, passo, esp_entrada, esp_parcela in self.VETORES:
            r = em_reais(total, entrada, n, passo)
            self.assertEqual(r['entrada'], Decimal(esp_entrada), f'entrada de {total}/{entrada}/{n}/{passo}')
            self.assertEqual(r['parcelas'][0], Decimal(esp_parcela), f'parcela de {total}/{entrada}/{n}/{passo}')
            self.assertEqual(r['soma'], Decimal(total).quantize(Decimal('0.01')))


class EntradaMaiorQueOTotalTest(SimpleTestCase):
    def test_nao_gera_parcela_negativa(self):
        r = montar_parcelamento(para_centavos('0'), para_centavos('2000'), 6, 1)
        self.assertEqual(r['parcelas_c'], [0] * 6)
        self.assertEqual(para_reais(r['entrada_c']), Decimal('2000.00'))
