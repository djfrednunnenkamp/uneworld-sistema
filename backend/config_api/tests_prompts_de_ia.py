"""PROMPTS DE IA — o texto que o sistema manda para a IA, editável.

Sem linha na tabela, vale o padrão escrito no sistema (o front decide isso). O
que o servidor garante: quem pode ler, quem pode escrever, que gravar duas vezes
a mesma chave ATUALIZA (não duplica) e que apagar volta ao padrão.
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from config_api.models import AIPrompt
from users_api.models import UserPermissions

URL = '/api/config/ai-prompts/'


class PromptsDeIATest(APITestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('zz_ia', 'zz_ia@teste.local', 'x')
        self.comum = get_user_model().objects.create_user('zz_comum_ia', 'zz_comum_ia@teste.local', 'x')
        UserPermissions.objects.get_or_create(user=self.comum)

    def test_grava_edita_e_restaura(self):
        self.client.force_authenticate(self.admin)
        r = self.client.post(URL, {'key': 'hoteis', 'text': 'Meu prompt de hotéis'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.data)
        self.assertEqual(AIPrompt.objects.get(key='hoteis').text, 'Meu prompt de hotéis')
        self.assertEqual(AIPrompt.objects.get(key='hoteis').updated_by, self.admin)

        # A MESMA chave de novo atualiza a linha — a tela manda "este prompt tem este texto".
        r = self.client.post(URL, {'key': 'hoteis', 'text': 'Outro texto'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(AIPrompt.objects.filter(key='hoteis').count(), 1)
        self.assertEqual(AIPrompt.objects.get(key='hoteis').text, 'Outro texto')

        # Restaurar padrão = apagar a linha.
        self.assertEqual(self.client.delete(f'{URL}hoteis/').status_code, 204)
        self.assertFalse(AIPrompt.objects.filter(key='hoteis').exists())

    def test_quem_usa_a_ia_consegue_ler_mas_nao_escrever(self):
        AIPrompt.objects.create(key='voos', text='Prompt dos voos')
        self.client.force_authenticate(self.comum)
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p['key'] for p in r.data], ['voos'])
        self.assertEqual(self.client.post(URL, {'key': 'hoteis', 'text': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(f'{URL}voos/').status_code, 403)

    def test_a_listagem_diz_quem_mexeu(self):
        self.client.force_authenticate(self.admin)
        self.client.post(URL, {'key': 'onibus', 'text': 'Mapa de assentos'}, format='json')
        r = self.client.get(URL)
        linha = next(p for p in r.data if p['key'] == 'onibus')
        self.assertEqual(linha['updated_by_name'], 'zz_ia')
        self.assertTrue(linha['updated_at'])
