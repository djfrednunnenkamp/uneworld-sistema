"""O QUE O SERVIDOR GUARDA DOS BLOCOS DO VOUCHER.

Dois problemas achados em 25/09/2026, montando os ajustes por lista:

1. a limpeza só conhecia cinco tipos de bloco — os da família "puxa do
   roteiro" (voos, hotéis, "o que não inclui", observações) eram criados pelo
   editor e jogados fora na gravação, em silêncio;
2. os AJUSTES desta lista (tirar/acrescentar item do que vem do roteiro) não
   tinham onde ficar.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from trips.models import PassengerList
from users_api.models import UserPermissions
from vouchers.models import VoucherList


class BlocosDoVoucherTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=self.u)
        p.voucher_view = True
        p.voucher_edit = True
        p.voucher_past = True
        p.save()
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='Lista com voucher')

    def _salvar(self, blocks):
        r = self.client.patch(f'/api/vouchers/{self.pl.id}/', {'blocks': blocks}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        return VoucherList.objects.get(passenger_list=self.pl).blocks

    def test_bloco_que_puxa_do_roteiro_nao_e_mais_descartado(self):
        salvos = self._salvar([
            {'id': 'b1', 'type': 'roteiro', 'source': 'flights', 'heading': 'Voos'},
            {'id': 'b2', 'type': 'info', 'field': 'info_not_included', 'heading': 'O que não inclui'},
        ])
        self.assertEqual([b['type'] for b in salvos], ['roteiro', 'info'])
        self.assertEqual(salvos[0]['source'], 'flights')
        self.assertEqual(salvos[1]['field'], 'info_not_included')

    def test_os_ajustes_desta_lista_sao_guardados(self):
        salvos = self._salvar([{'id': 'b1', 'type': 'inclusions', 'heading': 'O que inclui',
                                'ajustes': {'ocultos': ['Seguro-viagem'], 'extras': ['Jantar extra']}}])
        self.assertEqual(salvos[0]['ajustes'], {'ocultos': ['Seguro-viagem'], 'extras': ['Jantar extra']})

    def test_ajuste_vazio_nao_vira_sujeira_no_banco(self):
        salvos = self._salvar([{'id': 'b1', 'type': 'inclusions', 'ajustes': {'ocultos': [], 'extras': ['   ']}}])
        self.assertNotIn('ajustes', salvos[0])

    def test_ajuste_tem_teto(self):
        """Campo livre vindo da tela: uma lista de dez mil itens é um jeito
        silencioso de derrubar a geração do PDF depois."""
        salvos = self._salvar([{'id': 'b1', 'type': 'inclusions',
                                'ajustes': {'extras': [f'item {i}' for i in range(500)]}}])
        self.assertEqual(len(salvos[0]['ajustes']['extras']), 100)

    def test_tipo_desconhecido_continua_fora(self):
        salvos = self._salvar([{'id': 'b1', 'type': 'script'}, {'id': 'b2', 'type': 'title', 'text': 'Oi'}])
        self.assertEqual([b['type'] for b in salvos], ['title'])

    def test_campo_estranho_nao_entra(self):
        salvos = self._salvar([{'id': 'b1', 'type': 'title', 'text': 'Oi', 'onclick': 'alert(1)'}])
        self.assertEqual(set(salvos[0]), {'id', 'type', 'text'})
