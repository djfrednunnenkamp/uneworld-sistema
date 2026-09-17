"""DADOS BANCÁRIOS DA AGÊNCIA: várias chaves PIX e várias contas.

A chave PREFERIDA (a estrelinha — uma só) continua espelhada em `pix_key_type`/
`pix_key`: o contrato e a importação de CSV leem esses dois campos. A conta
preferida também é uma só.
"""
import importlib

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APITestCase

from .models import Agency

mig = importlib.import_module('agencies.migrations.0021_dados_bancarios')
mig_estrela = importlib.import_module('agencies.migrations.0022_preferida_nos_dados_bancarios')


class DadosBancariosTest(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('zz_banco', 'zz_banco@teste.local', 'x')
        self.client.force_authenticate(self.user)
        self.ag = Agency.objects.create(name='ZZ Agência Banco')

    def patch(self, dados):
        r = self.client.patch(f'/api/agencies/{self.ag.id}/', dados, format='json')
        self.ag.refresh_from_db()
        return r

    def test_varias_chaves_e_contas_e_a_preferida_vai_para_o_contrato(self):
        r = self.patch({
            'pix_keys': [{'key_type': 'cnpj', 'key': '12.345.678/0001-90'}, {'key_type': 'email', 'key': 'fin@ag.com', 'preferred': True}],
            'bank_accounts': [
                {'bank': '341 — Itaú Unibanco', 'account_type': 'Conta corrente', 'currency': 'brl', 'branch': '1234', 'account': '56789-0'},
                {'bank': 'Wise', 'account_type': 'Conta de pagamento', 'currency': 'USD', 'branch': '', 'account': '99887766', 'preferred': True},
            ],
        })
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((self.ag.pix_key_type, self.ag.pix_key), ('email', 'fin@ag.com'))
        self.assertEqual([k['preferred'] for k in self.ag.pix_keys], [False, True])
        self.assertEqual(self.ag.bank_accounts[0]['currency'], 'BRL')
        self.assertEqual([c['preferred'] for c in self.ag.bank_accounts], [False, True])
        self.assertEqual(r.data['bank_accounts'], self.ag.bank_accounts)

    def test_so_uma_estrela_de_cada_e_sem_estrela_a_primeira_e_a_preferida(self):
        self.patch({
            'pix_keys': [{'key_type': 'cpf', 'key': '1', 'preferred': True}, {'key_type': 'cpf', 'key': '2', 'preferred': True}],
            'bank_accounts': [{'bank': 'A', 'account': '1'}, {'bank': 'B', 'account': '2'}],
        })
        self.assertEqual([k['preferred'] for k in self.ag.pix_keys], [True, False])
        self.assertEqual([c['preferred'] for c in self.ag.bank_accounts], [True, False])
        self.assertEqual(self.ag.pix_key, '1')

    def test_linhas_em_branco_e_repetidas_saem(self):
        self.patch({
            'pix_keys': [{'key_type': 'email', 'key': ' '}, {'key_type': 'email', 'key': 'a@b.com'}, {'key_type': 'email', 'key': 'A@B.com'}],
            'bank_accounts': [{'bank': '', 'account_type': 'corrente', 'currency': 'BRL', 'branch': '', 'account': ''}],
        })
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'email', 'key': 'a@b.com', 'preferred': True}])
        self.assertEqual(self.ag.bank_accounts, [])

    def test_mover_a_estrela_troca_o_pix_do_contrato_e_apagar_tudo_limpa(self):
        self.patch({'pix_keys': [{'key_type': 'cpf', 'key': '111', 'preferred': True}, {'key_type': 'telefone', 'key': '(51) 9999-0000'}]})
        self.patch({'pix_keys': [{'key_type': 'cpf', 'key': '111'}, {'key_type': 'telefone', 'key': '(51) 9999-0000', 'preferred': True}]})
        self.assertEqual(self.ag.pix_key, '(51) 9999-0000')
        self.patch({'pix_keys': []})
        self.assertEqual((self.ag.pix_key, self.ag.pix_key_type), ('', ''))

    def test_quem_manda_so_o_par_antigo_troca_a_preferida_e_mantem_as_outras(self):
        self.patch({'pix_keys': [{'key_type': 'cpf', 'key': '111', 'preferred': True}, {'key_type': 'email', 'key': 'x@y.com'}]})
        self.patch({'pix_key_type': 'cnpj', 'pix_key': '999'})
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'cnpj', 'key': '999', 'preferred': True},
                                            {'key_type': 'email', 'key': 'x@y.com', 'preferred': False}])

    def test_tipo_de_pix_desconhecido_e_recusado(self):
        r = self.patch({'pix_keys': [{'key_type': 'bitcoin', 'key': 'abc'}]})
        self.assertEqual(r.status_code, 400)

    def test_listas_das_configuracoes_semeadas_e_abertas_para_ler(self):
        from config_api.models import ConfigBank, ConfigBankAccountType
        self.assertTrue(ConfigBank.objects.filter(name='341 — Itaú Unibanco').exists())
        self.assertEqual(ConfigBankAccountType.objects.count(), 3)
        comum = get_user_model().objects.create_user('zz_comum', 'zz_comum@teste.local', 'x')
        self.client.force_authenticate(comum)
        self.assertEqual(self.client.get('/api/config/banks/').status_code, 200)
        self.assertEqual(self.client.get('/api/config/bank-account-types/').status_code, 200)
        self.assertEqual(self.client.post('/api/config/banks/', {'name': 'Banco X'}, format='json').status_code, 403)

    def test_a_migracao_leva_o_pix_antigo_para_a_lista(self):
        Agency.objects.filter(pk=self.ag.pk).update(pix_key='fin@ag.com', pix_key_type='email', pix_keys=[])
        mig.pix_atual_vira_a_primeira_chave(django_apps, None)
        self.ag.refresh_from_db()
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'email', 'key': 'fin@ag.com'}])

    def test_a_migracao_da_estrela_marca_a_primeira(self):
        Agency.objects.filter(pk=self.ag.pk).update(pix_keys=[{'key_type': 'cpf', 'key': '1'}, {'key_type': 'cpf', 'key': '2'}],
                                                  bank_accounts=[{'bank': 'A', 'account': '1'}])
        mig_estrela.marcar_a_primeira(django_apps, None)
        self.ag.refresh_from_db()
        self.assertEqual([k['preferred'] for k in self.ag.pix_keys], [True, False])
        self.assertEqual(self.ag.bank_accounts[0]['preferred'], True)


class ImportacaoDoSistemaAnteriorTest(TestCase):
    """O CSV que vem do sistema antigo (Infotravel) traz a conta bancária numa
    célula só ("BANCO|TIPO|MOEDA|AGÊNCIA|CONTA"), o número no meio do endereço e
    colunas que aqui não têm campo próprio. Nada disso pode se perder."""

    def test_le_a_coluna_conta_com_tudo_junto(self):
        from agencies.importer import normalize_bank_accounts
        contas, avisos = normalize_bank_accounts('BANCO DO BRASIL S.A.|CONTA CORRENTE|BRL|3007-4|102888-0')
        self.assertEqual(avisos, [])
        self.assertEqual(contas, [{'bank': 'BANCO DO BRASIL S.A.', 'account_type': 'Conta corrente',
                                   'currency': 'BRL', 'branch': '3007-4', 'account': '102888-0', 'preferred': True}])
        # Fora do analyze o nome fica como veio; quem casa com Configurações › Bancos é o BancoIndex.

    def test_varias_contas_e_formatos_mais_curtos(self):
        from agencies.importer import normalize_bank_accounts
        contas, _ = normalize_bank_accounts('Itaú|POUPANÇA|BRL|1234|5678-9 // Nubank|0001|22222-2')
        self.assertEqual(len(contas), 2)
        self.assertEqual([c['preferred'] for c in contas], [True, False])
        # Sem a coluna de moeda, o 3º campo é a agência.
        self.assertEqual((contas[1]['branch'], contas[1]['account'], contas[1]['currency']), ('0001', '22222-2', ''))
        self.assertEqual(normalize_bank_accounts('')[0], [])

    def test_chaves_pix_da_coluna_nova_e_da_antiga(self):
        from agencies.importer import normalize_pix_keys
        novas = normalize_pix_keys('cnpj:28.888.222/0001-01 // email:fin@ag.com', '', '')
        self.assertEqual([k['key_type'] for k in novas], ['cnpj', 'email'])
        self.assertEqual([k['preferred'] for k in novas], [True, False])
        antiga = normalize_pix_keys('', 'email', 'fin@ag.com')
        self.assertEqual(antiga, [{'key_type': 'email', 'key': 'fin@ag.com', 'preferred': True}])
        self.assertEqual(normalize_pix_keys('', '', 'Aguardando PIX'), [])
        # A coluna antiga com duas chaves na mesma célula vira duas chaves.
        duas = normalize_pix_keys('', '', 'fin@ag.com // 51999990000')
        self.assertEqual([(k['key_type'], k['key']) for k in duas], [('email', 'fin@ag.com'), ('telefone', '51999990000')])

    def test_numero_sai_do_meio_do_endereco(self):
        from agencies.importer import separar_numero
        self.assertEqual(separar_numero('Rua Gino Benuzzi Nº 60 Cidade Industrial'),
                         ('Rua Gino Benuzzi Cidade Industrial', '60'))
        self.assertEqual(separar_numero('Av. Ipiranga, 1000'), ('Av. Ipiranga', '1000'))
        self.assertEqual(separar_numero('Rua Sem Número'), ('Rua Sem Número', ''))
        # O "Nº" também chega com o acento perdido.
        self.assertEqual(separar_numero('Rua Gino Benuzzi N\ufffd 60 Cidade Industrial'),
                         ('Rua Gino Benuzzi Cidade Industrial', '60'))

    def test_o_que_nao_tem_campo_proprio_vai_para_as_observacoes(self):
        from agencies.importer import observacoes_com_os_extras
        texto = observacoes_com_os_extras('', {
            'extra_meios_de_pagamento': 'CARTÃO DE CRÉDITO,DINHEIRO,PIX',
            'extra_unidade_responsavel': 'UNEWORLD VIAGENS E TURISMO',
            'unit_category': 'AGENCIAS (14),Tarifa NET',
        })
        self.assertIn('Meios de pagamento: CARTÃO DE CRÉDITO,DINHEIRO,PIX', texto)
        self.assertIn('Unidade responsável: UNEWORLD VIAGENS E TURISMO', texto)
        self.assertEqual(observacoes_com_os_extras('nota', {}), 'nota')

    def test_a_linha_inteira_do_relatorio_antigo(self):
        from agencies.importer import parse_csv_bytes, analyze_rows
        cabecalho = ('Id;Nome;Razão Social;Email;CNPJ;CPF;CEP;Endereço;Cidade;Estado;Bairro;Contato;Telefone;'
                     'Celular;Unidade Categoria;Promotor;Unidade Responsável;Atendente;Virtual;Meios de pagamento;'
                     'Comissão;Ativo?;Incluido por;Conta;Chave Pix;Limites;Faturamentos;Pontos de venda;Anexos;Categoria de venda')
        linha = ('472;PROMOTRIP VIAGENS;PROMOTRIP AGENCIA DE VIAGENS LTDA;evrrandro@promotrip.com.br;28888222000101;;'
                 '81350-070;Rua Gino Benuzzi Nº 60 Cidade Industrial ;CURITIBA;PR;Cidade Industrial;Evandro;41 33337030;'
                 '41 997898864;AGENCIAS (14),Tarifa NET;Vanessa - Promotora;UNEWORLD VIAGENS E TURISMO;Não definido;Não;'
                 'CARTÃO DE CRÉDITO,DINHEIRO,PIX;14%;Sim;27/01/21 09:06 - Charles;'
                 'BANCO DO BRASIL S.A.|CONTA CORRENTE|BRL|3007-4|102888-0;;;;;;AGENCIAS (14):14%, Tarifa NET:0% - Tarifa NET')
        linhas, mapa = parse_csv_bytes((cabecalho + '\n' + linha).encode('latin-1'))
        self.assertEqual(len(linhas), 1)
        for campo in ('name', 'company_name', 'email', 'cnpj', 'cep', 'street', 'city', 'state',
                      'neighborhood', 'responsible', 'phone', 'mobile', 'promoter', 'commission_rate',
                      'status', 'bank_accounts'):
            self.assertIn(campo, mapa, f'a coluna de {campo} não foi reconhecida')
        (r,), _ = analyze_rows(linhas)
        n = r['normalized']
        self.assertEqual(r['errors'], [])
        self.assertEqual(n['name'], 'PROMOTRIP VIAGENS')
        self.assertEqual(n['company_name'], 'PROMOTRIP AGENCIA DE VIAGENS LTDA')
        self.assertEqual(n['cnpj'], '28888222000101')
        self.assertEqual(n['email'], 'evrrandro@promotrip.com.br')
        self.assertEqual((n['cep'], n['city'], n['state'], n['neighborhood']), ('81350-070', 'CURITIBA', 'PR', 'Cidade Industrial'))
        self.assertEqual((n['street'], n['number']), ('Rua Gino Benuzzi Cidade Industrial', '60'))
        self.assertEqual((n['phone'], n['mobile'], n['responsible']), ('41 33337030', '41 997898864', 'Evandro'))
        self.assertEqual(str(n['commission_rate']), '14')
        self.assertEqual(n['status'], 'active')
        self.assertEqual(n['promoter_name'], 'Vanessa - Promotora')
        # O banco do arquivo casou com o cadastro (Configurações › Bancos).
        self.assertEqual(n['bank_accounts'], [{'bank': '001 — Banco do Brasil', 'account_type': 'Conta corrente',
                                               'currency': 'BRL', 'branch': '3007-4', 'account': '102888-0', 'preferred': True}])
        self.assertIn('Meios de pagamento: CARTÃO DE CRÉDITO,DINHEIRO,PIX', n['notes'])
        self.assertIn('Unidade responsável: UNEWORLD VIAGENS E TURISMO', n['notes'])

    def test_o_documento_e_gravado_com_mascara(self):
        from agencies.importer import parse_csv_bytes, analyze_rows, apply_rows
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.create_superuser('zz_imp', 'zz_imp@teste.local', 'x')
        csv = ('Nome;CNPJ;Email\n'
               'ZZ Máscara;28888222000101;mascara@zzteste.local\n')
        linhas, _ = parse_csv_bytes(csv.encode('utf-8'))
        apply_rows(linhas, 'create', u)
        ag = Agency.objects.get(name='ZZ Máscara')
        self.assertEqual(ag.cnpj, '28.888.222/0001-01')

    def test_cabecalho_com_acento_perdido_ainda_e_reconhecido(self):
        """O arquivo do sistema antigo chega com "Raz\ufffdo Social", "Comiss\ufffdo" e
        "Endere\ufffdo": a coluna era ignorada em silêncio e a agência entrava sem
        razão social, sem comissão e sem endereço."""
        from agencies.importer import campo_do_cabecalho, parse_csv_bytes, analyze_rows
        self.assertEqual(campo_do_cabecalho('Raz\ufffdo Social'), 'company_name')
        self.assertEqual(campo_do_cabecalho('Comiss\ufffdo'), 'commission_rate')
        self.assertEqual(campo_do_cabecalho('Endere\ufffdo'), 'street')
        self.assertEqual(campo_do_cabecalho('N\ufffdmero'), 'number')
        self.assertEqual(campo_do_cabecalho('Unidade Respons\ufffdvel'), 'extra_unidade_responsavel')
        # Palpite ambíguo ou coluna que não é nossa continuam de fora.
        self.assertIsNone(campo_do_cabecalho('Servi\ufffdo'))
        # "Conta" (conta bancária) e "Contato" (responsável) não se confundem.
        self.assertEqual(campo_do_cabecalho('Conta'), 'bank_accounts')
        self.assertEqual(campo_do_cabecalho('Contato'), 'responsible')

        cabecalho = ('Nome;Raz\ufffdo Social;Email;CNPJ;CEP;Endere\ufffdo;Cidade;Estado;Bairro;Contato;'
                     'Telefone;Comiss\ufffdo;Ativo?;Conta;Unidade Respons\ufffdvel')
        linha = ('ZZ ACENTO;ZZ ACENTO VIAGENS LTDA;acento@zzteste.local;19131243000197;90000-000;'
                 'Rua Teste N\u00ba 45 Centro;PORTO ALEGRE;RS;Centro;Ana;51 3333-2222;12,5%;Sim;'
                 'ITAU UNIBANCO|CONTA CORRENTE|BRL|1234|9999-9;UNEWORLD')
        linhas, mapa = parse_csv_bytes((cabecalho + '\n' + linha).encode('utf-8'))
        for campo in ('company_name', 'commission_rate', 'street'):
            self.assertIn(campo, mapa, f'{campo} continua sem ser reconhecido')
        (r,), _ = analyze_rows(linhas)
        n = r['normalized']
        self.assertEqual(n['company_name'], 'ZZ ACENTO VIAGENS LTDA')
        self.assertEqual(str(n['commission_rate']), '12.5')
        self.assertEqual((n['street'], n['number']), ('Rua Teste Centro', '45'))
        self.assertEqual(n['bank_accounts'][0]['branch'], '1234')
        self.assertIn('Unidade responsável: UNEWORLD', n['notes'])

