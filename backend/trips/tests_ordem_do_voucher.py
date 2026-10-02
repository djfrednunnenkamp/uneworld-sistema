"""OS VOUCHERS SAEM NA MESMA ORDEM DA LISTA DE PASSAGEIROS.

Pedido do Fred (02/10/2026): *"os vouchers seguem a mesma organização, a mesma
ordem de quartos da lista de passageiros; também dentro dos quartos, a mesma
ordem dos passageiros — pra ficar corrido um com o outro"*.

Antes eram duas ordens diferentes para o mesmo grupo de gente: o servidor
montava TODOS os quartos de casal primeiro e todo o resto depois, e a tela de
vouchers ainda ordenava os quartos pelo ALFABETO. Conferir voucher contra lista
— que é o que se faz antes de mandar — era pular de um lado ao outro do papel.

O que estes testes travam é o acordo entre duas regras que moram em arquivos
diferentes por terem donos diferentes: `trips/ordem_da_lista.ordem_visivel`
(servidor, dos vouchers) e `Uni_Front/src/utils/ordemVisivelDaLista.js` (tela e
PDFs da lista). Se uma andar sem a outra, o sintoma volta — e volta calado.
"""
from django.test import TestCase

from config_api.models import ConfigAccommodation
from passengers.models import Passenger
from trips.models import CrewRole, ListEnrollment, PassengerList
from trips.ordem_da_lista import ordem_visivel
from vouchers.build import build_entries


class OrdemDoVoucherTest(TestCase):
    def setUp(self):
        self.pl = PassengerList.objects.create(name='Minas ao Espírito Santo')
        ConfigAccommodation.objects.create(name='Duplo Casal', capacity=2, is_couple=True)
        ConfigAccommodation.objects.create(name='Duplo Twin', capacity=2)
        ConfigAccommodation.objects.create(name='Single', capacity=1)

    def inscrever(self, nome, acomodacao='', ordem=None, funcao=None):
        p = Passenger.objects.create(first_name=nome, last_name='Teste')
        e = ListEnrollment.objects.create(
            passenger_list=self.pl, passenger=p, accommodation=acomodacao,
            order_in_list=ordem if ordem is not None else ListEnrollment.objects.filter(passenger_list=self.pl).count(),
        )
        if funcao:
            e.crew_roles.add(CrewRole.objects.get_or_create(name=funcao)[0])
        return e

    # O cadastro grava o nome em MAIÚSCULAS (`Passenger.save`), e é assim que ele
    # chega ao voucher — os esperados abaixo seguem o que sai no papel.
    def nomes(self, entradas):
        """Os passageiros na ordem em que os vouchers saem — um voucher de casal
        entrega dois nomes de uma vez, que é como ele é impresso."""
        return [nome for e in entradas for nome in e['passengers']]

    def test_quartos_de_casal_nao_sobem_para_o_topo(self):
        """O ERRO ORIGINAL: o casal saía antes de quem entrou na lista primeiro.

        Aqui a Ana e o Bruno dividem um Duplo Casal e entraram DEPOIS da Carla —
        que, na lista, aparece acima deles. O voucher tem de respeitar isso."""
        self.inscrever('Carla', 'Single 1')
        self.inscrever('Ana', 'Duplo Casal 1')
        self.inscrever('Bruno', 'Duplo Casal 1')
        self.inscrever('Diego', 'Single 2')

        entradas = build_entries(self.pl)
        self.assertEqual(self.nomes(entradas), ['CARLA TESTE', 'ANA TESTE', 'BRUNO TESTE', 'DIEGO TESTE'])

    def test_a_ordem_e_a_mesma_que_a_lista_mostra(self):
        """A prova direta: percorrer a lista e percorrer os vouchers dá a mesma
        fila de gente. É o "corrido um com o outro" do pedido."""
        self.inscrever('Carla', 'Single 1')
        self.inscrever('Ana', 'Duplo Casal 1')
        self.inscrever('Bruno', 'Duplo Casal 1')
        self.inscrever('Elisa', 'Duplo Twin 1')
        self.inscrever('Fabio', 'Duplo Twin 1')
        self.inscrever('Guia', 'Equipe 1', funcao='Guia')
        self.inscrever('Helena')          # ainda sem quarto

        na_lista = [e.passenger.full_name for e in ordem_visivel(
            ListEnrollment.objects.filter(passenger_list=self.pl)
            .select_related('passenger').prefetch_related('crew_roles')
            .order_by('order_in_list', 'id'))]
        self.assertEqual(self.nomes(build_entries(self.pl)), na_lista)

    def test_quem_nao_tem_quarto_vem_primeiro_e_a_equipe_depois(self):
        """A ordem dos GRUPOS é a da tela: o trabalho que falta no alto, a
        equipe técnica em seguida, o resto na ordem em que entrou."""
        self.inscrever('Carla', 'Single 1')
        self.inscrever('Guia', 'Equipe 1', funcao='Guia')
        self.inscrever('Helena')          # sem quarto

        self.assertEqual(self.nomes(build_entries(self.pl)),
                         ['HELENA TESTE', 'GUIA TESTE', 'CARLA TESTE'])

    def test_dentro_do_quarto_a_ordem_e_a_dos_passageiros(self):
        """Num quarto que não é de casal, cada pessoa tem o seu voucher — e eles
        saem na ordem em que as pessoas aparecem na lista, não embaralhados."""
        self.inscrever('Elisa', 'Duplo Twin 1')
        self.inscrever('Fabio', 'Duplo Twin 1')
        self.inscrever('Gabi', 'Duplo Twin 2')

        self.assertEqual(self.nomes(build_entries(self.pl)),
                         ['ELISA TESTE', 'FABIO TESTE', 'GABI TESTE'])

    def test_o_quarto_de_casal_nasce_na_linha_do_primeiro_ocupante(self):
        """Um voucher só para o quarto, no lugar em que o quarto começa na
        lista — e com os dois nomes dentro."""
        self.inscrever('Ana', 'Duplo Casal 1')
        self.inscrever('Carla', 'Single 1')
        self.inscrever('Bruno', 'Duplo Casal 1')

        entradas = build_entries(self.pl)
        self.assertEqual([e['key'] for e in entradas][0], 'room:Duplo Casal 1')
        self.assertEqual(entradas[0]['passengers'], ['ANA TESTE', 'BRUNO TESTE'])
        self.assertEqual(self.nomes(entradas), ['ANA TESTE', 'BRUNO TESTE', 'CARLA TESTE'])

    def test_a_tela_de_vouchers_nao_reordena_o_que_o_servidor_mandou(self):
        """Ordenar pelo alfabeto na tela desfazia tudo isto — e era o que ela
        fazia (`[...map.entries()].sort(localeCompare)`)."""
        from pathlib import Path
        tela = (Path(__file__).resolve().parents[3] / 'Uni_Front' / 'src' / 'pages' / 'VoucherDetail.jsx')
        if not tela.exists():      # o back também roda sem o front ao lado
            self.skipTest('front não está neste checkout')
        fonte = tela.read_text(encoding='utf-8')
        trecho = fonte[fonte.index('const groups = useMemo'):]
        trecho = trecho[:trecho.index('}, [entries, q])')]
        self.assertNotIn('localeCompare', trecho,
                         'a tela voltou a ordenar os quartos pelo alfabeto')
        self.assertIn('return [...map.entries()]', trecho)
