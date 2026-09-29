"""Uma linha com e-mail de outro cadastro não derruba a importação (29/09/2026).

O e-mail do passageiro é único no banco, inclusive contra quem está na lixeira,
e a análise da planilha só enxerga os ATIVOS. Uma linha com o e-mail de um
passageiro excluído era tratada como nova, estourava o IntegrityError e o job
inteiro falhava ("Erro: Importando 161 passageiros… UNIQUE constraint failed").
"""
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from passengers.importer import apply_rows, ler_csv
from passengers.models import Passenger


def _linhas(*linhas):
    dados = ('﻿Nome completo;E-mail;CPF\n' + '\n'.join(linhas) + '\n').encode('utf-8')
    return ler_csv(dados)[0]


class EmailRepetidoNaoDerrubaAImportacaoTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', password='x')
        Passenger.objects.create(full_name='NA LIXEIRA', email='repetido@x.com',
                                 is_deleted=True, deleted_at=timezone.now())

    def test_linha_com_email_da_lixeira_vira_erro_e_as_outras_entram(self):
        resumo = apply_rows(_linhas(
            'Ana Souza;ana@x.com;',
            'Bruno Lima;repetido@x.com;',
            'Carla Dias;carla@x.com;',
        ), 'upsert', self.u)
        self.assertEqual(resumo['created'], 2)
        self.assertEqual(resumo['errors'], 1)
        erro = resumo['error_rows'][0]
        self.assertEqual(erro['name'].upper(), 'BRUNO LIMA')
        self.assertIn('repetido@x.com', erro['errors'][0])
        nomes = set(Passenger.objects.filter(is_deleted=False).values_list('full_name', flat=True))
        self.assertEqual(nomes, {'ANA SOUZA', 'CARLA DIAS'})

    def test_email_de_passageiro_ativo_com_outro_nome_tambem_nao_derruba(self):
        Passenger.objects.create(full_name='JA EXISTE', email='ativo@x.com')
        resumo = apply_rows(_linhas('Outra Pessoa;ativo@x.com;', 'Dora Reis;dora@x.com;'), 'create', self.u)
        # A análise casa pelo e-mail (duplicada) e o modo create pula; o que
        # importa é o job terminar e a linha boa entrar.
        self.assertEqual(Passenger.objects.filter(full_name='DORA REIS').count(), 1)
        self.assertEqual(resumo['total'], 2)
