"""DADOS BANCÁRIOS DA AGÊNCIA: várias chaves PIX e várias contas.

A primeira chave é a PRINCIPAL e continua espelhada em `pix_key_type`/`pix_key`
— o contrato e a importação de CSV leem esses dois campos.
"""
import importlib

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .models import Agency

mig = importlib.import_module('agencies.migrations.0021_dados_bancarios')


class DadosBancariosTest(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('zz_banco', 'zz_banco@teste.local', 'x')
        self.client.force_authenticate(self.user)
        self.ag = Agency.objects.create(name='ZZ Agência Banco')

    def patch(self, dados):
        r = self.client.patch(f'/api/agencies/{self.ag.id}/', dados, format='json')
        self.ag.refresh_from_db()
        return r

    def test_varias_chaves_e_contas_e_a_primeira_vai_para_o_contrato(self):
        r = self.patch({
            'pix_keys': [{'key_type': 'cnpj', 'key': '12.345.678/0001-90'}, {'key_type': 'email', 'key': 'fin@ag.com'}],
            'bank_accounts': [
                {'bank': '341 — Itaú', 'account_type': 'corrente', 'currency': 'brl', 'branch': '1234', 'account': '56789-0'},
                {'bank': 'Wise', 'account_type': 'pagamento', 'currency': 'USD', 'branch': '', 'account': '99887766'},
            ],
        })
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(self.ag.pix_keys), 2)
        self.assertEqual((self.ag.pix_key_type, self.ag.pix_key), ('cnpj', '12.345.678/0001-90'))
        self.assertEqual(self.ag.bank_accounts[0]['currency'], 'BRL')
        self.assertEqual(self.ag.bank_accounts[1], {'bank': 'Wise', 'account_type': 'pagamento', 'currency': 'USD', 'branch': '', 'account': '99887766'})
        self.assertEqual(r.data['bank_accounts'], self.ag.bank_accounts)

    def test_linhas_em_branco_e_repetidas_saem(self):
        self.patch({
            'pix_keys': [{'key_type': 'email', 'key': ' '}, {'key_type': 'email', 'key': 'a@b.com'}, {'key_type': 'email', 'key': 'A@B.com'}],
            'bank_accounts': [{'bank': '', 'account_type': 'corrente', 'currency': 'BRL', 'branch': '', 'account': ''}],
        })
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'email', 'key': 'a@b.com'}])
        self.assertEqual(self.ag.bank_accounts, [])

    def test_trocar_a_ordem_troca_a_principal_e_apagar_tudo_limpa(self):
        self.patch({'pix_keys': [{'key_type': 'cpf', 'key': '111'}, {'key_type': 'telefone', 'key': '(51) 9999-0000'}]})
        self.patch({'pix_keys': [{'key_type': 'telefone', 'key': '(51) 9999-0000'}, {'key_type': 'cpf', 'key': '111'}]})
        self.assertEqual(self.ag.pix_key, '(51) 9999-0000')
        self.patch({'pix_keys': []})
        self.assertEqual((self.ag.pix_key, self.ag.pix_key_type), ('', ''))

    def test_quem_manda_so_o_par_antigo_troca_a_principal_e_mantem_as_outras(self):
        self.patch({'pix_keys': [{'key_type': 'cpf', 'key': '111'}, {'key_type': 'email', 'key': 'x@y.com'}]})
        self.patch({'pix_key_type': 'cnpj', 'pix_key': '999'})
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'cnpj', 'key': '999'}, {'key_type': 'email', 'key': 'x@y.com'}])

    def test_tipo_desconhecido_e_recusado(self):
        r = self.patch({'pix_keys': [{'key_type': 'bitcoin', 'key': 'abc'}]})
        self.assertEqual(r.status_code, 400)
        r = self.patch({'bank_accounts': [{'bank': 'X', 'account_type': 'investimento', 'account': '1'}]})
        self.assertEqual(r.status_code, 400)

    def test_a_migracao_leva_o_pix_antigo_para_a_lista(self):
        Agency.objects.filter(pk=self.ag.pk).update(pix_key='fin@ag.com', pix_key_type='email', pix_keys=[])
        mig.pix_atual_vira_a_primeira_chave(django_apps, None)
        self.ag.refresh_from_db()
        self.assertEqual(self.ag.pix_keys, [{'key_type': 'email', 'key': 'fin@ag.com'}])
