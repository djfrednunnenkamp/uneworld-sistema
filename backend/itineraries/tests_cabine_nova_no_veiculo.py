"""Cabine nova no veículo aparece nos roteiros que já o usam.

A cópia das cabines para o roteiro é congelada de propósito (renomear uma cabine
no cadastro não pode mexer num roteiro vendido). ACRESCENTAR é outra coisa: a
cabine que não existia não tem preço, contrato nem reserva — trazê-la só faz o
roteiro oferecer o que o veículo tem.

O caso real: cadastrar o trem, colocá-lo no roteiro e só DEPOIS criar os setores
dele deixava o roteiro sem cabine nenhuma, e o custo de trem não tinha o que
oferecer.
"""
from django.test import TestCase

from config_api.models import ConfigAccommodation, ConfigBoat, ConfigBoatSector, ConfigShipCabin
from itineraries.models import Itinerary, ItineraryBoat


class CabineNovaNoVeiculoTest(TestCase):
    def setUp(self):
        ConfigAccommodation.objects.all().delete()
        ConfigAccommodation.objects.create(name='Single', capacity=1)
        ConfigAccommodation.objects.create(name='Duplo Casal', capacity=2, is_couple=True)
        self.rot = Itinerary.objects.create(name='Europa de trem', has_trem=True)
        self.trem = ConfigBoat.objects.create(name='Glacier Express', kind='trem')

    def cabines(self, kind='trem'):
        return sorted(ConfigShipCabin.objects.filter(itinerary=self.rot, kind=kind)
                      .values_list('category', 'name'))

    def test_setor_criado_depois_do_veiculo_entrar_chega_ao_roteiro(self):
        ItineraryBoat.objects.create(itinerary=self.rot, config_boat=self.trem, name='Glacier Express', kind='trem')
        self.assertEqual(self.cabines(), [])            # o trem ainda não tinha setor nenhum
        ConfigBoatSector.objects.create(boat=self.trem, name='Primeira classe')
        self.assertEqual(self.cabines(), [('Primeira classe', 'Duplo Casal'), ('Primeira classe', 'Single')])
        # e a próxima cabine do veículo também chega, sem repetir a anterior
        ConfigBoatSector.objects.create(boat=self.trem, name='Panorâmica')
        self.assertEqual(len(self.cabines()), 4)

    def test_o_veiculo_que_nao_esta_no_roteiro_nao_mexe_nele(self):
        outro = ConfigBoat.objects.create(name='Trem de outro roteiro', kind='trem')
        ItineraryBoat.objects.create(itinerary=self.rot, config_boat=self.trem, name='Glacier Express', kind='trem')
        ConfigBoatSector.objects.create(boat=outro, name='Executiva')
        self.assertEqual(self.cabines(), [])

    def test_navio_e_trem_com_o_mesmo_nome_de_cabine_nao_se_atrapalham(self):
        # A cabine do roteiro é por VEÍCULO: "Primeira classe" no trem e no navio
        # são duas coisas, e uma não pode impedir a outra de ser criada.
        navio = ConfigBoat.objects.create(name='MSC', kind='navio')
        ItineraryBoat.objects.create(itinerary=self.rot, config_boat=navio, name='MSC', kind='navio')
        ItineraryBoat.objects.create(itinerary=self.rot, config_boat=self.trem, name='Glacier', kind='trem')
        ConfigBoatSector.objects.create(boat=navio, name='Primeira classe')
        ConfigBoatSector.objects.create(boat=self.trem, name='Primeira classe')
        self.assertEqual(len(self.cabines('navio')), 2)
        self.assertEqual(len(self.cabines('trem')), 2)


class CabineJaNoRoteiroPorOutroNomeTest(TestCase):
    """Correlacionar depois não pode duplicar a cabine que já está no roteiro.

    A cabine entra com o nome do veículo quando ainda não há correspondência;
    ligada depois ao catálogo, ela passa a valer pelo nome de lá. Se a cópia
    olhasse só o nome novo, a MESMA cabine entraria outra vez — duas linhas para
    a mesma coisa, as duas no seletor de custo.
    """
    def test_nao_duplica_a_cabine_que_ganhou_nome_de_catalogo(self):
        from itineraries.views import copiar_cabines_do_navio
        ConfigAccommodation.objects.all().delete()
        ConfigAccommodation.objects.create(name='Single', capacity=1)
        rot = Itinerary.objects.create(name='Cruzeiro')
        navio = ConfigBoat.objects.create(name='MSC')
        setor = ConfigBoatSector.objects.create(boat=navio, name='Janela')     # já copia "Janela · Single"
        vinculo = ItineraryBoat.objects.create(itinerary=rot, config_boat=navio, name='MSC')
        copiar_cabines_do_navio(vinculo, forcar=True)
        self.assertEqual(list(ConfigShipCabin.objects.filter(itinerary=rot).values_list('category', flat=True)), ['Janela'])

        # agora ela é correlacionada com a cabine "Varanda" do catálogo
        catalogo = ConfigShipCabin.objects.create(name='Varanda')
        setor.equivalent = catalogo
        setor.save()
        copiar_cabines_do_navio(vinculo, forcar=True)
        self.assertEqual(ConfigShipCabin.objects.filter(itinerary=rot).count(), 1)   # continua uma só
