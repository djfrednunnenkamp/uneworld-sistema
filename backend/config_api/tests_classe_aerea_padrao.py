"""A estrelinha das classes aéreas: qual delas já vem escolhida no custo aéreo.

Quase todo roteiro vende sempre na mesma classe, e escolhê-la a cada custo é
digitação à toa. Em Configurações › Classes aéreas uma classe leva a estrela; ao
lançar um custo aéreo NOVO, ela já vem preenchida.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from .models import ConfigFlightClass


class ClasseAereaPadraoTest(APITestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('chefe', 'chefe@x.com', 'Senha!2345')
        self.client.force_authenticate(self.user)
        self.economica = ConfigFlightClass.objects.create(name='Econômica de teste')
        self.executiva = ConfigFlightClass.objects.create(name='Executiva de teste')

    def test_marcar_uma_desmarca_a_outra(self):
        """Duas classes padrão fariam o custo escolher sozinho qual usar."""
        self.client.patch(f'/api/config/flight-classes/{self.economica.id}/', {'is_default': True}, format='json')
        self.client.patch(f'/api/config/flight-classes/{self.executiva.id}/', {'is_default': True}, format='json')
        self.economica.refresh_from_db(); self.executiva.refresh_from_db()
        self.assertFalse(self.economica.is_default)
        self.assertTrue(self.executiva.is_default)
        self.assertEqual(ConfigFlightClass.objects.filter(is_default=True).count(), 1)

    def test_desmarcar_deixa_sem_padrao(self):
        self.client.patch(f'/api/config/flight-classes/{self.executiva.id}/', {'is_default': True}, format='json')
        self.client.patch(f'/api/config/flight-classes/{self.executiva.id}/', {'is_default': False}, format='json')
        self.assertEqual(ConfigFlightClass.objects.filter(is_default=True).count(), 0)

    def test_a_estrela_vem_na_listagem(self):
        """É por ela que a tela do custo sabe qual classe preencher."""
        self.client.patch(f'/api/config/flight-classes/{self.executiva.id}/', {'is_default': True}, format='json')
        dados = self.client.get('/api/config/flight-classes/').json()
        padrao = [c['name'] for c in dados if c['is_default']]
        self.assertEqual(padrao, ['Executiva de teste'])

    def test_classe_de_roteiro_tem_a_propria_estrela(self):
        """Roteiro com classes próprias não divide a estrela com o cadastro geral."""
        from itineraries.models import Itinerary
        roteiro = Itinerary.objects.create(name='Com classes próprias')
        propria = ConfigFlightClass.objects.create(name='Executiva do grupo', itinerary=roteiro)
        self.client.patch(f'/api/config/flight-classes/{self.executiva.id}/', {'is_default': True}, format='json')
        self.client.patch(f'/api/config/flight-classes/{propria.id}/', {'is_default': True}, format='json')
        self.executiva.refresh_from_db(); propria.refresh_from_db()
        self.assertTrue(self.executiva.is_default, 'marcar a do roteiro não pode apagar a do cadastro geral')
        self.assertTrue(propria.is_default)
