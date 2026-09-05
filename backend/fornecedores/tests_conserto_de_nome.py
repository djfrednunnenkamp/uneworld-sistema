"""O conserto dos fornecedores que vieram com a linha do CSV presa no nome."""
import io

from django.core.management import call_command
from django.test import TestCase

from .importer import parse_csv_bytes, ImportError_
from .models import Fornecedor
from .management.commands.consertar_nomes_de_fornecedor import desmontar

LINHA = 'A-ROSA CRUISES,Ativo,Operadora,,ROSTOCK,ALEMANHA,,,A-ROSA FLUSSSCHIFF GMBH,,339'


class DesmontarTests(TestCase):
    def test_reconhece_a_linha_inteira(self):
        d = desmontar(LINHA)
        self.assertEqual(d['name'], 'A-ROSA CRUISES')
        self.assertEqual(d['city'], 'ROSTOCK')
        self.assertEqual(d['country'], 'ALEMANHA')
        self.assertEqual(d['company_name'], 'A-ROSA FLUSSSCHIFF GMBH')

    def test_nome_de_verdade_com_virgula_fica_como_esta(self):
        # "VIAGENS ABREU, LTDA" é nome, não linha de CSV.
        self.assertIsNone(desmontar('VIAGENS ABREU, LTDA'))
        self.assertIsNone(desmontar('Hotel Bem-te-vi'))
        self.assertIsNone(desmontar(''))


class ComandoTests(TestCase):
    def test_simulacao_nao_grava_e_aplicar_grava(self):
        f = Fornecedor.objects.create(name=LINHA)
        saida = io.StringIO()
        call_command('consertar_nomes_de_fornecedor', stdout=saida)
        f.refresh_from_db()
        self.assertEqual(f.name, LINHA)                 # simulação não mexeu
        self.assertIn('1', saida.getvalue())

        call_command('consertar_nomes_de_fornecedor', '--aplicar', stdout=io.StringIO())
        f.refresh_from_db()
        self.assertEqual(f.name, 'A-ROSA CRUISES')
        self.assertEqual(f.city, 'ROSTOCK')
        self.assertEqual(f.company_name, 'A-ROSA FLUSSSCHIFF GMBH')

    def test_nao_sobrescreve_o_que_alguem_ja_arrumou_a_mao(self):
        f = Fornecedor.objects.create(name=LINHA, city='Porto Alegre')
        call_command('consertar_nomes_de_fornecedor', '--aplicar', stdout=io.StringIO())
        f.refresh_from_db()
        self.assertEqual(f.name, 'A-ROSA CRUISES')
        self.assertEqual(f.city, 'Porto Alegre')        # a mão manda

    def test_documento_vai_para_o_campo_certo(self):
        f = Fornecedor.objects.create(name='7 Coqueiros,Ativo,,,,,,30903019000109,,,535')
        call_command('consertar_nomes_de_fornecedor', '--aplicar', stdout=io.StringIO())
        f.refresh_from_db()
        self.assertEqual(f.name, '7 Coqueiros')
        self.assertEqual(f.cnpj, '30903019000109')
        self.assertEqual(f.person_type, 'juridica')


class SeparadorMisturadoTests(TestCase):
    def test_arquivo_com_cabecalho_e_linhas_em_separadores_diferentes_e_recusado(self):
        # Foi assim que 1.400 fornecedores nasceram com o nome errado.
        data = ('Nome;Status;Categoria;Abreviatura Cia;Cidade;País;CPF;CNPJ;Razão Social;Rede Fornecedor;Cod\n'
                + LINHA + '\n').encode('utf-8')
        with self.assertRaises(ImportError_) as e:
            parse_csv_bytes(data)
        self.assertIn('separador', str(e.exception).lower())

    def test_arquivo_normal_continua_passando(self):
        data = ('Nome;Status;Cidade\nA-ROSA;Ativo;Rostock\n').encode('utf-8')
        rows, mapping = parse_csv_bytes(data)
        self.assertEqual(rows[0]['name'], 'A-ROSA')
        data2 = ('Nome,Status,Cidade\nA-ROSA,Ativo,Rostock\n').encode('utf-8')
        rows2, _ = parse_csv_bytes(data2)
        self.assertEqual(rows2[0]['city'], 'Rostock')
