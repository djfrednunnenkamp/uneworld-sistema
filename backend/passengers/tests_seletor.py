"""A LISTA ENXUTA DOS SELETORES (`?para=seletor`).

O pop-up de escolher passageiro precisa da lista INTEIRA para achar qualquer
pessoa (com dez mil cadastradas, carregar uma fatia é responder "nenhum
resultado" para o nome certo). Mandar as vinte colunas da listagem — mais os
nomes das agências de cada um — só para desenhar um nome custa megabytes e
segundos por abertura de pop-up.

Mesmo desenho já usado em agências e usuários. O que estes testes travam: o
recorte de campos (nada sensível vaza pelo caminho curto) e o escopo, que
continua valendo — lista enxuta não é lista sem regra.
"""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from passengers.models import Passenger
from users_api.models import UserPermissions


class ListaEnxutaDoSeletorTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência X')
        p = Passenger.objects.create(full_name='Fred Nunnenkamp', cpf='12345678901', email='f@x.com')
        p.agencies.add(self.ag)

    def test_o_seletor_traz_so_o_que_a_linha_mostra(self):
        r = self.client.get('/api/passengers/?para=seletor')
        self.assertEqual(r.status_code, 200, r.data)
        linha = (r.data['results'] if 'results' in r.data else r.data)[0]
        # `gender` entrou em 18/09: o contrato usa o gênero para palpitar a
        # acomodação (casal × twin) assim que duas pessoas são escolhidas, e sem
        # ele um contrato NOVO saía sempre "Duplo Twin". Continua não vindo nada
        # de sensível — nem nascimento, nem passaporte, nem agências.
        self.assertEqual(set(linha.keys()), {'id', 'full_name', 'cpf', 'email', 'gender'})
        self.assertEqual(linha['full_name'], 'FRED NUNNENKAMP')  # o nome é gravado em maiúsculas

    def test_a_listagem_normal_continua_completa(self):
        r = self.client.get('/api/passengers/')
        linha = (r.data['results'] if 'results' in r.data else r.data)[0]
        self.assertIn('agency_names', linha)
        self.assertIn('birth_date', linha)

    def test_rascunho_de_outra_pessoa_nao_aparece_no_seletor(self):
        outro = User.objects.create_user('outro', 'o@x.com', 'pw12345678')
        Passenger.objects.create(full_name='Rascunho alheio', status='rascunho', created_by=outro)
        r = self.client.get('/api/passengers/?para=seletor')
        nomes = [x['full_name'] for x in (r.data['results'] if 'results' in r.data else r.data)]
        self.assertNotIn('Rascunho alheio', nomes)


    def test_a_listagem_manda_os_campos_que_a_busca_da_tela_usa(self):
        """A busca da TELA é client-side (`utils/camposDeBusca.js`): ela só acha
        pelo que chega no payload. Se um destes campos sair da listagem, a busca
        do navegador emudece para ele sem ninguém perceber — e o sintoma é o pior
        possível ("procurei pelo CPF e não achou").

        Do lado do front, `camposDeBusca.test.js` cobra o par: que a busca leia
        cada um destes campos."""
        r = self.client.get('/api/passengers/')
        linha = (r.data['results'] if 'results' in r.data else r.data)[0]
        for campo in ('full_name', 'first_name', 'last_name', 'email', 'phone1', 'mobile',
                      'cpf', 'rg', 'passport', 'birth_date', 'nationality', 'gender',
                      'diet_type', 'city', 'state', 'status', 'agency_names',
                      'is_foreign', 'is_verified', 'docs_a_conferir'):
            self.assertIn(campo, linha, f'a listagem de passageiros parou de mandar "{campo}"')
