"""A categoria do roteiro tem DUAS opções, e ninguém inventa uma terceira.

Era cadastro livre em Configurações, e virou o que todo cadastro livre vira:
"Lucho", "luchofffff", "Categorias de Roteiro" — nomes de teste e enganos ao
lado dos dois valores que a operação usa. A pergunta tem duas respostas (a
viagem sai do país ou não), então o cadastro saiu da tela e a API ficou só de
leitura: o formulário do roteiro escolhe entre as duas, e nada cria uma terceira
pelas costas depois que a tela sumiu.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from config_api.models import ConfigItineraryCategory
from users_api.models import UserPermissions


class CategoriaDoRoteiroTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)

    def test_migracao_deixou_as_duas(self):
        """As duas nascem com o banco — é a migração 0163 que as garante."""
        nomes = sorted(ConfigItineraryCategory.objects.values_list('name', flat=True))
        self.assertEqual(nomes, ['Internacional', 'Nacional'])

    def test_a_lista_continua_aberta_para_ler(self):
        r = self.client.get('/api/config/itinerary-categories/')
        self.assertEqual(r.status_code, 200)
        nomes = sorted(c['name'] for c in (r.data.get('results') if isinstance(r.data, dict) else r.data))
        self.assertEqual(nomes, ['Internacional', 'Nacional'])

    def test_ninguem_cria_uma_terceira(self):
        r = self.client.post('/api/config/itinerary-categories/', {'name': 'Lucho'}, format='json')
        self.assertEqual(r.status_code, 405, 'criar categoria tem de ser recusado')
        self.assertEqual(ConfigItineraryCategory.objects.count(), 2)

    def test_ninguem_renomeia_nem_apaga(self):
        alvo = ConfigItineraryCategory.objects.get(name='Nacional')
        r = self.client.patch(f'/api/config/itinerary-categories/{alvo.pk}/', {'name': 'Outra'}, format='json')
        self.assertEqual(r.status_code, 405)
        r = self.client.delete(f'/api/config/itinerary-categories/{alvo.pk}/')
        self.assertEqual(r.status_code, 405)
        alvo.refresh_from_db()
        self.assertEqual(alvo.name, 'Nacional')
