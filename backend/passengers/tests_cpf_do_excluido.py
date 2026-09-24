"""UM CPF, UM CADASTRO — inclusive contra quem está na lixeira.

Relato do Fred (24/09/2026): ele criou um passageiro, excluiu, e ao cadastrar
de novo com o MESMO CPF o sistema criou a segunda ficha da mesma pessoa.

A exclusão aqui é reversível (a pessoa vai para a lixeira e pode voltar), mas a
conferência de CPF olhava só os vivos. O que se quer ao digitar o CPF de quem
está na lixeira não é uma ficha nova — é REATIVAR a que já existe, com os
documentos e as viagens dela.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from passengers.models import Passenger
from users_api.models import UserPermissions


class CpfDoExcluidoTest(TestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.cpf = '069.309.480-04'
        self.p = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.cpf)

    def _check(self, cpf=None):
        return self.client.get('/api/passengers/check-cpf/', {'cpf': cpf or self.cpf, 'claim': 1})

    def test_o_excluido_aparece_na_conferencia_de_cpf(self):
        self.p.is_deleted = True
        self.p.save(update_fields=['is_deleted'])
        r = self._check()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['exists'])
        self.assertTrue(r.json()['deleted'], 'a tela precisa saber que ele está na lixeira')
        self.assertEqual(r.json()['id'], self.p.id)

    def test_o_vivo_ganha_do_excluido(self):
        """Dois cadastros com o mesmo CPF (dado antigo): a ficha ATIVA é a
        resposta — reativar a outra seria criar o problema de novo."""
        self.p.is_deleted = True
        self.p.save(update_fields=['is_deleted'])
        vivo = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.cpf)
        r = self._check()
        self.assertEqual(r.json()['id'], vivo.id)
        self.assertNotIn('deleted', r.json())

    def test_o_cpf_do_excluido_nao_cria_outro_cadastro(self):
        """A porta do cadastro (tela e API) recusa — e diz o que fazer."""
        self.p.is_deleted = True
        self.p.save(update_fields=['is_deleted'])
        r = self.client.post('/api/passengers/', {'first_name': 'Ana', 'last_name': 'Lima', 'cpf': self.cpf}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('EXCLUÍDO', str(r.json()['cpf']))
        self.assertEqual(Passenger.objects.filter(cpf=self.cpf).count(), 1)

    def test_cpf_repetido_entre_vivos_tambem_nao_passa(self):
        r = self.client.post('/api/passengers/', {'first_name': 'Outra', 'last_name': 'Pessoa', 'cpf': self.cpf}, format='json')
        self.assertEqual(r.status_code, 400, r.content)

    def test_editar_o_proprio_cadastro_continua_valendo(self):
        """A conferência não pode acusar a pessoa contra ela mesma."""
        r = self.client.patch(f'/api/passengers/{self.p.id}/', {'cpf': self.cpf}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_so_os_digitos_contam(self):
        """Ninguém digita a pontuação do mesmo jeito duas vezes."""
        self.p.is_deleted = True
        self.p.save(update_fields=['is_deleted'])
        r = self._check(cpf='06930948004')
        self.assertTrue(r.json().get('deleted'))

    def test_agencia_nao_enxerga_o_excluido_de_outra(self):
        """O mesmo isolamento do vivo: nada de revelar quem foi apagado lá dentro."""
        ag_dele, ag_minha = Agency.objects.create(name='OUTRA'), Agency.objects.create(name='MINHA')
        self.p.agencies.add(ag_dele)
        self.p.is_deleted = True
        self.p.save(update_fields=['is_deleted'])
        user_ag = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        UserPermissions.objects.get_or_create(user=user_ag)
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=ag_minha, user=user_ag)
        c = APIClient()
        c.force_authenticate(user_ag)
        r = c.get('/api/passengers/check-cpf/', {'cpf': self.cpf, 'claim': 1})
        # Ou a porta nem abre (sem permissão), ou ela responde que não existe —
        # o que não pode é revelar que há alguém apagado lá dentro.
        if r.status_code == 200:
            self.assertFalse(r.json()['exists'])
            self.assertNotIn('id', r.json())
        else:
            self.assertIn(r.status_code, (401, 403))

    def test_o_rascunho_nao_e_cobrado(self):
        """A ficha se salva sozinha enquanto se digita: cobrar o CPF no meio da
        digitação encheria a tela de erro por um cadastro que ainda não existe.
        Quem recusa é o salvamento de verdade."""
        r = self.client.post('/api/passengers/',
                             {'first_name': 'Meio', 'last_name': 'Caminho', 'cpf': self.cpf, 'status': 'rascunho'},
                             format='json')
        self.assertEqual(r.status_code, 201, r.content)

    def test_a_ficha_repetida_que_ja_existe_continua_editavel(self):
        """O banco tem repetições de antes desta regra (e das planilhas, que
        entram por fora do serializer). Cobrar na edição travaria justamente as
        fichas que alguém abriu para ARRUMAR — o que a regra impede é criar
        mais uma."""
        gemea = Passenger.objects.create(first_name='Ana', last_name='Lima', cpf=self.cpf)
        r = self.client.patch(f'/api/passengers/{gemea.id}/',
                              {'cpf': self.cpf, 'first_name': 'Ana Maria'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        # Mas TROCAR o CPF para o de outra pessoa continua recusado.
        outra = Passenger.objects.create(first_name='Bia', last_name='Melo', cpf='111.444.777-35')
        r2 = self.client.patch(f'/api/passengers/{gemea.id}/', {'cpf': outra.cpf}, format='json')
        self.assertEqual(r2.status_code, 400, r2.content)
