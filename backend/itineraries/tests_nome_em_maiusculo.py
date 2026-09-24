"""O NOME DO ROTEIRO É MAIÚSCULO — venha de onde vier.

Pedido do Fred (23/09/2026). O nome aparece em tudo o que sai da casa (lista de
passageiros, contrato, PDF, voucher, etiqueta), e vinha de vários caminhos —
tela, importação, "montar com IA", duplicação, API —, cada um com a caixa que a
pessoa digitou naquele dia.

Normalizar na TELA deixaria de fora todos os outros caminhos, então quem
normaliza é o `save()`: é por onde todos passam. E o slug NÃO muda junto, que é
o que permite fazer isso sem quebrar endereço público nenhum.
"""
from django.test import TestCase

from itineraries.models import Itinerary


class NomeEmMaiusculoTest(TestCase):
    def test_salvar_deixa_maiusculo(self):
        r = Itinerary.objects.create(name='china imperial')
        r.refresh_from_db()
        self.assertEqual(r.name, 'CHINA IMPERIAL')

    def test_acento_tambem(self):
        """`upper()` do Python trata acento; o `UPPER()` do SQLite não — é por
        isso que a conta é feita em Python."""
        r = Itinerary.objects.create(name='são paulo e região')
        r.refresh_from_db()
        self.assertEqual(r.name, 'SÃO PAULO E REGIÃO')

    def test_espaco_em_volta_some(self):
        r = Itinerary.objects.create(name='  egito  ')
        self.assertEqual(r.name, 'EGITO')

    def test_editar_depois_continua_maiusculo(self):
        r = Itinerary.objects.create(name='EGITO')
        r.name = 'egito e jordânia'
        r.save()
        r.refresh_from_db()
        self.assertEqual(r.name, 'EGITO E JORDÂNIA')

    def test_o_slug_nao_muda_com_a_caixa(self):
        """É o que permite normalizar os nomes antigos sem quebrar endereço
        público: `slugify` já minúscula tudo."""
        r = Itinerary.objects.create(name='China Imperial')
        slug = r.slug
        r.name = 'CHINA IMPERIAL'
        r.save()
        r.refresh_from_db()
        self.assertEqual(r.slug, slug)

    def test_nome_vazio_nao_quebra(self):
        r = Itinerary.objects.create(name='')
        self.assertEqual(r.name, '')

    def test_pela_API_tambem(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient
        from users_api.models import UserPermissions
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = u.is_staff = True
        u.save()
        UserPermissions.objects.get_or_create(user=u)
        cli = APIClient()
        cli.force_authenticate(u)
        r = cli.post('/api/itineraries/', {'name': 'peru e bolívia'}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Itinerary.objects.get(pk=r.data['id']).name, 'PERU E BOLÍVIA')
