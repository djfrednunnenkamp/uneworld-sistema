"""A categoria de custo padrão do fornecedor.

É ela que o pop-up de custo do roteiro puxa quando alguém escolhe o fornecedor —
por isso precisa viajar na listagem (a busca do pop-up) e aceitar PATCH de um
campo só (o aprendizado ao salvar o custo).
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from users_api.models import UserPermissions
from .models import Fornecedor

BASE = '/api/fornecedores/'


class CategoriaDeCustoTests(APITestCase):
    def setUp(self):
        u = User.objects.create_user('op', password='pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(user=u)
        self.f = Fornecedor.objects.create(name='AC Hotel Sea', category='hotel')

    def test_nasce_vazia(self):
        self.assertEqual(self.f.cost_category, '')

    def test_a_listagem_leva_a_categoria_de_custo(self):
        Fornecedor.objects.filter(pk=self.f.pk).update(cost_category='Hospedagem')
        r = self.client.get(BASE, {'search': 'AC Hotel'})
        linha = (r.data.get('results') or r.data)[0]
        self.assertEqual(linha['cost_category'], 'Hospedagem')

    def test_patch_de_um_campo_so_nao_derruba_o_resto(self):
        r = self.client.patch(f'{BASE}{self.f.pk}/', {'cost_category': 'Contingência'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.f.refresh_from_db()
        self.assertEqual(self.f.cost_category, 'Contingência')
        self.assertEqual(self.f.name, 'AC Hotel Sea')      # nada mais mudou
        self.assertEqual(self.f.category, 'hotel')

    def test_pode_ser_esvaziada(self):
        Fornecedor.objects.filter(pk=self.f.pk).update(cost_category='Hospedagem')
        self.client.patch(f'{BASE}{self.f.pk}/', {'cost_category': ''}, format='json')
        self.f.refresh_from_db()
        self.assertEqual(self.f.cost_category, '')
