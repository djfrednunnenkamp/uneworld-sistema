"""A CAMA QUE SOBROU, OFERECIDA — a vaga "a compartilhar".

Pedido do Fred (25/09/2026): *"quando tem um duplo que acomoda duas pessoas e
só tem uma nesse quarto, eu clico num botão e a linha de baixo diz bem
claramente 'a compartilhar'. Daí eu posso definir a pessoa que vai compartilhar,
ou botar agência. E se eu botar uma pessoa dentro desse quarto, some esse
negócio. O botão só aparece se tiver um lugar sobrando no quarto."*

A vaga é um BLOQUEIO SEM DONO: ocupa o lugar (o quarto deixa de ter vaga livre)
e diz, escrito, que espera alguém. Quando o nome aparece, ela deixa de ser
oferta e vira a pessoa.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from passengers.models import Passenger
from trips.models import ListEnrollment, PassengerList
from users_api.models import UserPermissions


class VagaACompartilharTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='China · Março')
        self.ana = Passenger.objects.create(first_name='Ana', last_name='Lima')

    def _criar(self, **extra):
        dados = {'is_block': True, 'a_compartilhar': True, 'block_quantity': 1,
                 'accommodation': 'Duplo Twin 1', 'enrollment_status': 'pendente'}
        dados.update(extra)
        return self.client.post(f'/api/trips/lists/{self.pl.id}/passageiros/', dados, format='json')

    def test_a_vaga_nasce_sem_nome_de_agencia(self):
        """Ela não é de ninguém ainda — exigir o nome da agência (como no
        bloqueio) mataria a ideia."""
        r = self._criar()
        self.assertEqual(r.status_code, 201, r.content)
        e = ListEnrollment.objects.get()
        self.assertTrue(e.a_compartilhar)
        self.assertTrue(e.is_block)
        self.assertEqual(e.block_agency, '')
        self.assertEqual(e.accommodation, 'Duplo Twin 1')

    def test_o_bloqueio_de_agencia_continua_exigindo_o_nome(self):
        """A porta é a mesma; o que muda é a natureza da vaga."""
        r = self.client.post(f'/api/trips/lists/{self.pl.id}/passageiros/',
                             {'is_block': True, 'block_quantity': 1}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_ao_dizer_quem_vai_a_oferta_acaba(self):
        """Vincular o passageiro é o caminho normal — e a linha deixa de ser
        uma oferta para ser a pessoa."""
        self._criar()
        e = ListEnrollment.objects.get()
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{e.id}/',
                              {'passenger': self.ana.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        e.refresh_from_db()
        self.assertFalse(e.a_compartilhar)
        self.assertFalse(e.is_block)
        self.assertEqual(e.passenger_id, self.ana.id)
        # E continua no mesmo quarto: quem compartilha dorme onde a cama estava.
        self.assertEqual(e.accommodation, 'Duplo Twin 1')

    def test_a_agencia_pode_reservar_a_vaga_sem_ela_deixar_de_ser_oferta(self):
        """*"ou ir lá e botar agência"*: a vaga passa a ter dono comercial, mas
        continua sendo a cama à espera de um nome."""
        from agencies.models import Agency
        ag = Agency.objects.create(name='PROMOTRIP')
        self._criar()
        e = ListEnrollment.objects.get()
        r = self.client.patch(f'/api/trips/lists/{self.pl.id}/passageiros/{e.id}/',
                              {'agency': ag.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        e.refresh_from_db()
        self.assertEqual(e.agency_id, ag.id)
        self.assertTrue(e.a_compartilhar, 'ter agência não é ter passageiro')

    def test_a_tela_recebe_a_marca(self):
        self._criar()
        r = self.client.get(f'/api/trips/lists/{self.pl.id}/passageiros/')
        self.assertEqual(r.status_code, 200, r.content)
        linha = r.json()[0]
        self.assertTrue(linha['a_compartilhar'])
