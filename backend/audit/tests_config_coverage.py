"""Toda linha de Configurações deixa rastro no Log do Sistema.

Cadastrar, editar e apagar um item de Configurações é mudança de regra do
negócio: quem cria uma bandeira de cartão, um cargo ou um gateway está mexendo
no que todo o resto do sistema vai usar. Sete telas ficaram fora da lista de
modelos auditados quando foram criadas (cargos, conectores de IA, adquirentes,
bandeiras, taxas, reservas e gabaritos de documento) — e a mudança simplesmente
não aparecia em lugar nenhum.

O primeiro teste é o guarda-costas: modelo novo em `config_api` sem rótulo na
whitelist quebra aqui, na hora, em vez de virar um buraco descoberto meses
depois.
"""
from decimal import Decimal

from django.apps import apps
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from audit.models import AuditLog
from audit.tracking import TRACKED_MODELS
from config_api.models import CardBrand, ConfigJobRole, PaymentGateway, GatewayFee
from users_api.models import UserPermissions


class TodaConfiguracaoEAuditadaTest(APITestCase):
    def test_nenhum_modelo_de_configuracoes_fica_de_fora(self):
        fora = sorted(m.__name__ for m in apps.get_models()
                      if m._meta.app_label == 'config_api' and m.__name__ not in TRACKED_MODELS)
        self.assertEqual(fora, [], 'Modelo de Configurações sem auditoria: '
                                   'acrescente o rótulo em audit/tracking.py::TRACKED_MODELS')


def _admin():
    u = User.objects.create_user('adm', 'adm@x.com', 'Sx7!kdue92Lm')
    u.is_superuser = True
    u.is_staff = True
    u.save()
    UserPermissions.objects.get_or_create(user=u)
    return u


class CicloDeVidaNoLogTest(APITestCase):
    """Criar → editar → apagar pela API, e as três coisas no log."""

    def setUp(self):
        self.client.force_login(_admin())

    def _logs(self, model_name, acao):
        return AuditLog.objects.filter(model_name=model_name, action=acao)

    def test_cargo_criado_editado_e_apagado(self):
        r = self.client.post('/api/config/job-roles/', {'name': 'Gerência'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content[:200])
        pk = r.json()['id']
        self.assertTrue(self._logs('ConfigJobRole', 'create').exists(), 'criar cargo não foi logado')

        r = self.client.patch(f'/api/config/job-roles/{pk}/', {'name': 'Gerência Comercial'}, format='json')
        self.assertEqual(r.status_code, 200)
        log = self._logs('ConfigJobRole', 'update').first()
        self.assertIsNotNone(log, 'editar cargo não foi logado')
        # O diff usa o rótulo do campo ("Nome"), não o nome técnico.
        self.assertIn('Nome', log.changes)
        self.assertEqual(log.changes['Nome']['depois'], 'Gerência Comercial')

        self.assertEqual(self.client.delete(f'/api/config/job-roles/{pk}/').status_code, 204)
        self.assertTrue(self._logs('ConfigJobRole', 'delete').exists(), 'apagar cargo não foi logado')

    def test_bandeira_de_cartao(self):
        r = self.client.post('/api/config/card-brands/', {'name': 'Visa'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content[:200])
        self.assertTrue(self._logs('CardBrand', 'create').exists())

    def test_arredondamento_padrao_dos_pagamentos(self):
        """O passo de arredondamento é regra de dinheiro: mudar o padrão muda o
        valor da parcela de todo roteiro que ainda herda dele. Ficou de fora da
        lista quando a tela foi criada."""
        r = self.client.patch('/api/config/payment-settings/',
                              {'installment_rounding': '5.00'}, format='json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        log = self._logs('PaymentSettings', 'update').first()
        self.assertIsNotNone(log, 'mudar o arredondamento padrão não foi logado')
        # No log vai o rótulo da tela, não o nome do campo no banco.
        self.assertEqual(log.changes['Arredondamento das parcelas (R$)']['depois'], '5.00')

    def test_importar_geografia_deixa_uma_linha_no_log(self):
        """A importação grava em lote (sem signal): 300 cidades novas não
        deixavam rastro. É UMA linha com os números — 300 linhas afogariam o
        resto do dia."""
        AuditLog.objects.all().delete()
        r = self.client.post('/api/config/geo/action/', {
            'mode': 'merge',
            'rows': [{'continente': 'Europa', 'pais': 'Portugal', 'estado': 'Lisboa', 'cidade': 'Sintra'}],
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        log = AuditLog.objects.filter(action='import', model_name='ConfigCountry').first()
        self.assertIsNotNone(log, 'importar geografia não foi logado')
        self.assertIn('Países', log.changes)
        self.assertEqual(AuditLog.objects.filter(action='import').count(), 1, 'uma linha por importação')

    def test_troca_da_tabela_de_taxas_aparece_no_log(self):
        """A tabela é trocada inteira (delete + bulk_create): os dois burlam o
        signal, então é um evento manual no gateway — sem ele, a mudança que mais
        mexe em dinheiro era a única invisível."""
        gw = PaymentGateway.objects.create(name='Stone')
        visa = CardBrand.objects.create(name='Visa')
        GatewayFee.objects.create(gateway=gw, brand=visa, installments=1, percent=Decimal('3.00'))
        AuditLog.objects.all().delete()

        r = self.client.put(f'/api/config/gateways/{gw.pk}/fees/',
                            [{'brand': visa.pk, 'installments': 1, 'percent': '2.50'},
                             {'brand': visa.pk, 'installments': 2, 'percent': '4.10'}], format='json')
        self.assertEqual(r.status_code, 200, r.content[:200])
        log = self._logs('PaymentGateway', 'update').first()
        self.assertIsNotNone(log, 'trocar a tabela de taxas não foi logado')
        self.assertEqual(log.changes['Tabela de taxas']['antes'], '1 linha(s)')
        self.assertEqual(log.changes['Tabela de taxas']['depois'], '2 linha(s)')
