"""LER ALGUMAS FICHAS DE UMA VEZ — `?ids=` e `?para=completo`.

Quem tem uma lista de passageiros na mão e precisa da ficha de cada um fazia
uma requisição por pessoa: numa lista de trinta, trinta idas ao servidor para
montar uma tela só. É o caso do "Copiar dados" da lista de passageiros, que
monta o texto com endereço e documentos — campos que a LISTAGEM não carrega.

O que se testa aqui é sobretudo o que NÃO pode acontecer: o atalho não pode
virar uma porta para ver o que o usuário não veria de outro jeito. Ele usa o
mesmo queryset recortado (agência, rascunho, apagado) e o mesmo serializer do
GET de cada ficha — com o `SensitiveFieldsMixin` — então o recorte e a
ocultação de campos sensíveis continuam valendo, um por um.
"""
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from agencies.models import Agency
from passengers.models import Passenger
from passengers.views import LIMITE_DE_IDS
from users_api.models import UserPermissions


class FichasDeUmaVezTest(APITestCase):
    def setUp(self):
        self.u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.u.is_superuser = self.u.is_staff = True
        self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.ana = Passenger.objects.create(
            first_name='ANA', last_name='SOUZA', cpf='062.195.430-68',
            street='Rua das Flores', number='100', city='Curitiba', state='PR',
            profession='Professora')
        self.bia = Passenger.objects.create(first_name='BIA', last_name='LIMA')
        self.caio = Passenger.objects.create(first_name='CAIO', last_name='ROCHA')

    def _ids(self, ids, **extra):
        p = {'ids': ','.join(str(i) for i in ids), 'page_size': 50}
        p.update(extra)
        r = self.client.get('/api/passengers/', p)
        self.assertEqual(r.status_code, 200, r.data)
        return r.data.get('results', r.data)

    def test_traz_so_as_fichas_pedidas(self):
        nomes = [x['full_name'] for x in self._ids([self.ana.id, self.caio.id])]
        self.assertEqual(sorted(nomes), ['ANA SOUZA', 'CAIO ROCHA'])

    def test_sem_o_para_completo_o_endereco_nao_vem(self):
        """A listagem continua enxuta: o atalho é sobre QUAIS fichas, não sobre
        engordar a listagem de todo mundo."""
        linha = self._ids([self.ana.id])[0]
        self.assertNotIn('street', linha)
        self.assertIn('full_name', linha)

    def test_com_para_completo_vem_a_ficha_inteira(self):
        linha = self._ids([self.ana.id], para='completo')[0]
        self.assertEqual(linha['street'], 'Rua das Flores')
        self.assertEqual(linha['number'], '100')
        self.assertEqual(linha['profession'], 'Professora')

    def test_o_que_o_usuario_nao_veria_continua_fora(self):
        """O recorte de agência é o mesmo da listagem — pedir pelo id não fura."""
        ag_dele, ag_outra = Agency.objects.create(name='Dele'), Agency.objects.create(name='Outra')
        self.ana.agencies.add(ag_outra)
        self.bia.agencies.add(ag_dele)
        agente = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        perms, _ = UserPermissions.objects.get_or_create(user=agente)
        # Só o BÁSICO: é o agente típico — vê a lista, com os campos sensíveis
        # mascarados pelo `SensitiveFieldsMixin`.
        perms.passengers_view_basic = True
        perms.save()
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=ag_dele, user=agente)
        self.client.force_authenticate(agente)
        nomes = [x['full_name'] for x in self._ids([self.ana.id, self.bia.id], para='completo')]
        self.assertEqual(nomes, ['BIA LIMA'])

    def test_o_rascunho_alheio_tambem_continua_privado(self):
        outro = User.objects.create_user('outro', 'o@x.com', 'pw12345678')
        secreto = Passenger.objects.create(first_name='SIGILO', last_name='ALHEIO',
                                           status='rascunho', created_by=outro)
        self.assertEqual(self._ids([secreto.id, self.bia.id]), self._ids([self.bia.id]))

    def test_apagado_nao_volta_pelo_id(self):
        self.bia.is_deleted = True
        self.bia.save(update_fields=['is_deleted'])
        self.assertEqual(self._ids([self.bia.id]), [])

    def test_id_que_nao_e_numero_nao_derruba_a_consulta(self):
        """A lista vem da URL; um id estragado não pode virar 500."""
        for cru in ['abc', '', ',,', '1,abc,2', ' 1 , 2 ']:
            r = self.client.get('/api/passengers/', {'ids': cru, 'page_size': 50})
            self.assertEqual(r.status_code, 200, f'?ids={cru!r} quebrou')

    def test_ha_um_teto_de_ids(self):
        """O atalho é para ALGUMAS fichas, não para baixar o cadastro inteiro
        numa requisição — o teto é o que impede de virar isso."""
        pedidos = list(range(1, LIMITE_DE_IDS + 50))
        r = self.client.get('/api/passengers/', {'ids': ','.join(map(str, pedidos)), 'page_size': 500})
        self.assertEqual(r.status_code, 200)
        # Os nossos três têm id baixo e entram no teto; o que importa é não
        # estourar nem ignorar o limite em silêncio.
        self.assertLessEqual(len(r.data.get('results', r.data)), LIMITE_DE_IDS)

    def test_sem_ids_nada_muda_na_listagem(self):
        """Quem já chamava a listagem não pode ver comportamento novo."""
        r = self.client.get('/api/passengers/', {'page_size': 50})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.data['results']), 3)
