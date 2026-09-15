"""DADOS BANCÁRIOS DA AGÊNCIA: várias chaves PIX e várias contas.

A chave PREFERIDA (a estrelinha — uma só) continua espelhada em `pix_key_type`/
`pix_key`: o contrato e a importação de CSV leem esses dois campos. A conta
preferida também é uma só.
"""
import importlib

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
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
