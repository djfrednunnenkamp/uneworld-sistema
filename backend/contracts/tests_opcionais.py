"""OPCIONAIS DO CONTRATO — o adicional vendido à parte, por pessoa.

O opcional não está no preço do pacote (o roteiro o exclui do cálculo de
propósito): quem compra o pacote não paga por ele, paga quem quiser. Por isso a
escolha é POR PESSOA — e por isso ele soma ao total do contrato pelo que cada um
leva, e não como uma linha solta de valor (o que o `ContractAdjustment` já fazia,
sem saber dizer de quem era).

O que estes testes travam: a conta do total (serializer) e a da conferência
(review.py) — duas implementações da mesma aritmética, que precisam bater —, e o
vínculo por PASSAGEIRO sobreviver a uma gravação (os hóspedes são apagados e
recriados a cada save; uma FK para eles perderia a escolha).
"""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from agencies.models import Agency
from contracts.models import Contract
from contracts.review import build_review_data
from passengers.models import Passenger
from users_api.models import UserPermissions


class OpcionaisDoContratoTest(TestCase):
    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência X')
        self.p1 = Passenger.objects.create(full_name='Fred')
        self.p2 = Passenger.objects.create(full_name='Maria')

    def _criar(self, **extra):
        payload = {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'Pacote',
            'base_currency': 'USD', 'exchange_rate': '5.00',
            'accommodation_lines': [
                {'accommodation_label': 'Duplo', 'capacity': 2,
                 'value_per_person_usd': '1000.00', 'taxes_usd': '0.00', 'quantity': 2},
            ],
            **extra,
        }
        r = self.client.post('/api/contracts/', payload, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def test_opcional_soma_por_pessoa_no_total(self):
        d = self._criar(optionals=[
            {'optional_id': 'i7k3a9x', 'name': 'Passeio de balão',
             'unit_value_usd': '250.00', 'passengers': [self.p1.id, self.p2.id]},
            {'optional_id': 'i9z', 'name': 'City tour',
             'unit_value_usd': '80.00', 'passengers': [self.p1.id]},
        ])
        # 2 × 1000 (acomodação) + 250×2 + 80×1
        self.assertEqual(Decimal(d['total_usd']), Decimal('2580.00'))
        self.assertEqual(Decimal(d['total_brl']), Decimal('12900.00'))
        self.assertEqual(Decimal(d['optionals'][0]['total_usd']), Decimal('500.00'))

    def test_opcional_sem_ninguem_nao_soma(self):
        d = self._criar(optionals=[
            {'optional_id': 'i1', 'name': 'Mergulho', 'unit_value_usd': '300.00', 'passengers': []},
        ])
        self.assertEqual(Decimal(d['total_usd']), Decimal('2000.00'))

    def test_sem_opcional_o_total_continua_o_mesmo(self):
        d = self._criar()
        self.assertEqual(Decimal(d['total_usd']), Decimal('2000.00'))
        self.assertEqual(d['optionals'], [])

    def test_a_escolha_sobrevive_a_uma_gravacao(self):
        # Os hóspedes são apagados e recriados a cada save; o opcional aponta para
        # o PASSAGEIRO justamente para não ir junto.
        d = self._criar(
            guests=[{'passenger': self.p1.id, 'room_group': 1},
                    {'passenger': self.p2.id, 'room_group': 1}],
            optionals=[{'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00',
                        'passengers': [self.p2.id]}])
        r = self.client.patch(f'/api/contracts/{d["id"]}/', {'package_name': 'Outro nome'}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['optionals'][0]['passengers'], [self.p2.id])
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('2250.00'))

    def test_editar_troca_quem_leva(self):
        d = self._criar(optionals=[
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00', 'passengers': [self.p1.id]}])
        r = self.client.patch(f'/api/contracts/{d["id"]}/', {'optionals': [
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00',
             'passengers': [self.p1.id, self.p2.id]}]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('2500.00'))
        self.assertEqual(len(r.data['optionals']), 1)

    def test_remover_todos_os_opcionais_devolve_o_total(self):
        d = self._criar(optionals=[
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00', 'passengers': [self.p1.id]}])
        r = self.client.patch(f'/api/contracts/{d["id"]}/', {'optionals': []}, format='json')
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('2000.00'))

    def test_valor_negativo_e_recusado(self):
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'P',
            'optionals': [{'name': 'X', 'unit_value_usd': '-10.00', 'passengers': []}],
        }, format='json')
        self.assertEqual(r.status_code, 400)

    def test_a_conferencia_faz_a_mesma_conta_do_contrato(self):
        # review.py refaz o total por fora; divergir daria "os totais não batem"
        # num contrato correto.
        d = self._criar(optionals=[
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00',
             'passengers': [self.p1.id, self.p2.id]}])
        c = Contract.objects.get(pk=d['id'])
        rev = build_review_data(c)
        self.assertEqual(Decimal(rev['optionals_total_usd']), Decimal('500.00'))
        self.assertEqual(Decimal(rev['total_usd']), Decimal(d['total_usd']))
        self.assertEqual(rev['optionals'][0]['passengers'], ['FRED', 'MARIA'])


class ValorDoOpcionalPrecisaDePermissaoTest(TestCase):
    """O valor de um opcional vem do roteiro; mexer nele é permissão à parte.

    Sem `contracts_optionals_price`, quem edita o contrato continua escolhendo
    QUEM leva — mas o valor gravado é mantido. É o mesmo desenho das cláusulas
    personalizadas: o campo não vem, em vez de o servidor recusar o contrato
    inteiro por causa de um número que a tela nem deixou digitar.
    """
    def setUp(self):
        self.ag = Agency.objects.create(name='Agência Y')
        self.p1 = Passenger.objects.create(full_name='Fred')
        self.dono = self._usuario('dono', preco=True)
        self.vendedor = self._usuario('vend', preco=False)
        self.client = APIClient()
        self.client.force_authenticate(self.dono)
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'P',
            'base_currency': 'USD', 'exchange_rate': '5.00',
            'optionals': [{'optional_id': 'i1', 'name': 'Balão',
                           'unit_value_usd': '250.00', 'passengers': [self.p1.id]}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.cid = r.data['id']

    def _usuario(self, nome, preco):
        u = User.objects.create_user(nome, f'{nome}@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.contracts_view = True; p.contracts_edit = True
        p.contracts_optionals_price = preco
        p.save()
        return u

    def test_sem_permissao_o_valor_gravado_e_mantido(self):
        self.client.force_authenticate(self.vendedor)
        r = self.client.patch(f'/api/contracts/{self.cid}/', {'optionals': [
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '10.00', 'passengers': [self.p1.id]},
        ]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(Decimal(r.data['optionals'][0]['unit_value_usd']), Decimal('250.00'))

    def test_sem_permissao_ainda_se_escolhe_quem_leva(self):
        p2 = Passenger.objects.create(full_name='Maria')
        self.client.force_authenticate(self.vendedor)
        r = self.client.patch(f'/api/contracts/{self.cid}/', {'optionals': [
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '250.00',
             'passengers': [self.p1.id, p2.id]},
        ]}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(len(r.data['optionals'][0]['passengers']), 2)
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('500.00'))

    def test_com_permissao_o_valor_muda(self):
        self.client.force_authenticate(self.dono)
        r = self.client.patch(f'/api/contracts/{self.cid}/', {'optionals': [
            {'optional_id': 'i1', 'name': 'Balão', 'unit_value_usd': '300.00', 'passengers': [self.p1.id]},
        ]}, format='json')
        self.assertEqual(Decimal(r.data['optionals'][0]['unit_value_usd']), Decimal('300.00'))
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('300.00'))


class RetirarOAereoDescontaTest(TestCase):
    """Retirar o aéreo é o único item da lista que TIRA valor.

    O pacote traz a passagem; quem chega por conta própria não paga por ela. O
    desconto vem do roteiro (o valor "sem o aéreo" da saída escolhida) e é POR
    PESSOA, como o resto da lista — num contrato de quatro, dois podem chegar
    voando com o grupo e dois por fora.
    """
    def setUp(self):
        u = User.objects.create_user('op2', 'op2@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência Z')
        self.p1 = Passenger.objects.create(full_name='Fred')
        self.p2 = Passenger.objects.create(full_name='Maria')

    def _criar(self, optionals):
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'Pacote',
            'base_currency': 'USD', 'exchange_rate': '5.00',
            'accommodation_lines': [{'accommodation_label': 'Duplo', 'capacity': 2,
                                     'value_per_person_usd': '1000.00', 'taxes_usd': '0.00', 'quantity': 2}],
            'optionals': optionals,
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def test_retirada_do_aereo_desconta_por_pessoa(self):
        d = self._criar([{'kind': 'sem_aereo', 'name': 'Sem o aéreo (Curitiba)',
                          'unit_value_usd': '400.00', 'passengers': [self.p1.id, self.p2.id]}])
        self.assertEqual(Decimal(d['total_usd']), Decimal('1200.00'))    # 2000 − 800
        self.assertEqual(Decimal(d['optionals'][0]['total_usd']), Decimal('-800.00'))

    def test_adicional_e_retirada_convivem_no_mesmo_contrato(self):
        d = self._criar([
            {'kind': 'adicional', 'optional_id': 'i1', 'name': 'Balão',
             'unit_value_usd': '250.00', 'passengers': [self.p1.id]},
            {'kind': 'sem_aereo', 'name': 'Sem o aéreo', 'unit_value_usd': '400.00',
             'passengers': [self.p2.id]},
        ])
        self.assertEqual(Decimal(d['total_usd']), Decimal('1850.00'))    # 2000 + 250 − 400

    def test_a_conferencia_faz_a_mesma_conta(self):
        d = self._criar([{'kind': 'sem_aereo', 'name': 'Sem o aéreo',
                          'unit_value_usd': '400.00', 'passengers': [self.p1.id]}])
        rev = build_review_data(Contract.objects.get(pk=d['id']))
        self.assertEqual(Decimal(rev['optionals_total_usd']), Decimal('-400.00'))
        self.assertEqual(Decimal(rev['total_usd']), Decimal(d['total_usd']))
        self.assertEqual(rev['optionals'][0]['kind'], 'sem_aereo')

    def test_sem_ninguem_nao_desconta(self):
        d = self._criar([{'kind': 'sem_aereo', 'name': 'Sem o aéreo',
                          'unit_value_usd': '400.00', 'passengers': []}])
        self.assertEqual(Decimal(d['total_usd']), Decimal('2000.00'))


class PayloadComOrderNaoDerrubaAGravacaoTest(TestCase):
    """O cliente pode mandar `order` — e mandava.

    `order` é campo gravável do serializer, então a tela envia a posição junto de
    cada filho. O `_save_children` também passava a posição, e o `create()`
    recebia o mesmo argumento duas vezes: 500 no meio da gravação, com a tela
    dizendo só "Erro ao salvar contrato". Quem manda na ordem é a POSIÇÃO na
    lista (é a ordem em que a tela mostra); o `order` do payload é descartado.
    """
    def setUp(self):
        u = User.objects.create_user('op3', 'op3@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient()
        self.client.force_authenticate(u)
        self.ag = Agency.objects.create(name='Agência W')
        self.p1 = Passenger.objects.create(full_name='Fred')

    def test_todos_os_filhos_aceitam_order_no_payload(self):
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'P',
            'base_currency': 'USD', 'exchange_rate': '5.00',
            'accommodation_lines': [{'accommodation_label': 'Single', 'capacity': 1,
                                     'value_per_person_usd': '1000.00', 'taxes_usd': '0.00',
                                     'quantity': 1, 'order': 0}],
            'guests': [{'passenger': self.p1.id, 'room_group': 1, 'order': 0}],
            'optionals': [{'kind': 'adicional', 'optional_id': 'i1', 'name': 'Balão',
                           'unit_value_usd': '250.00', 'passengers': [self.p1.id], 'order': 0}],
            'adjustments': [{'description': 'Taxa', 'kind': 'acrescimo', 'mode': 'valor',
                             'value_usd': '10.00', 'order': 0}],
            'installments': [{'kind': 'parcela', 'installment_number': 1, 'value_brl': '6300.00',
                              'due_date': '2026-10-03', 'order': 0}],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(Decimal(r.data['total_usd']), Decimal('1260.00'))   # 1000 + 250 + 10
        self.assertEqual(len(r.data['optionals']), 1)

    def test_a_ordem_gravada_e_a_da_lista_e_nao_a_do_payload(self):
        # `order` invertido no payload: quem vale é a posição, que é a ordem em
        # que a tela mostra as linhas.
        r = self.client.post('/api/contracts/', {
            'agency': self.ag.id, 'contratante': self.p1.id, 'package_name': 'P',
            'optionals': [
                {'name': 'Primeiro', 'unit_value_usd': '10.00', 'passengers': [], 'order': 99},
                {'name': 'Segundo', 'unit_value_usd': '20.00', 'passengers': [], 'order': 0},
            ],
        }, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual([o['name'] for o in r.data['optionals']], ['Primeiro', 'Segundo'])
