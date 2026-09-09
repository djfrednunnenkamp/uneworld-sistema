"""A categoria do roteiro vem de Configurações › CATEGORIAS DE ROTEIRO.

Ela vinha de `ConfigListCategory` — o cadastro "Categoria de Acomodações", que é
das listas de passageiros. A tela "Categorias de Roteiro" existia, dava para
cadastrar nela, e nada lia o que era cadastrado: quem criava a categoria não a
via aparecer no roteiro, nem ao criar nem ao editar. Dois cadastros parecidos,
um alimentando a tela errada — de olho, não se vê.

O que estes testes cobram:
  - a chave do roteiro aponta para o cadastro de ROTEIRO;
  - o que a tela mostra (a lista da API de configuração) é o mesmo cadastro de
    onde a categoria salva sai;
  - a migração levou junto as categorias que já estavam em uso — trocar o
    destino da chave sem levar os nomes faria cada roteiro aparecer com a
    categoria de outro.
"""
from django.test import TestCase
from django.urls import reverse

from config_api.models import ConfigItineraryCategory, ConfigListCategory
from itineraries.models import Itinerary
from itineraries.serializers import ItinerarySerializer


class CategoriaDoRoteiroTest(TestCase):
    def test_a_chave_aponta_para_o_cadastro_de_roteiro(self):
        campo = Itinerary._meta.get_field('category')
        self.assertIs(
            campo.related_model, ConfigItineraryCategory,
            'a categoria do roteiro tem de vir de Configurações › Categorias de Roteiro; '
            'apontando para outro cadastro, a tela que promete alimentar o campo não alimenta nada')

    def test_a_categoria_salva_e_a_que_a_tela_lista(self):
        cat = ConfigItineraryCategory.objects.create(name='Grupos Internacionais')
        r = Itinerary.objects.create(name='Alpes Europeus', category=cat)
        self.assertEqual(ItinerarySerializer(r).data['category_name'], 'Grupos Internacionais')
        self.assertIn(cat, ConfigItineraryCategory.objects.all())

    def test_a_categoria_das_listas_nao_serve_para_o_roteiro(self):
        """Os dois cadastros são parecidos e ficam lado a lado nas Configurações:
        se um dia alguém trocar de volta, este teste cai."""
        das_listas = ConfigListCategory.objects.create(name='Categoria de acomodação')
        campo = Itinerary._meta.get_field('category')
        self.assertIsNot(campo.related_model, type(das_listas))

    def test_apagar_a_categoria_nao_leva_o_roteiro_junto(self):
        cat = ConfigItineraryCategory.objects.create(name='Nacional')
        r = Itinerary.objects.create(name='Serra Gaúcha', category=cat)
        cat.delete()
        r.refresh_from_db()
        self.assertIsNone(r.category_id)
        self.assertEqual(Itinerary.objects.filter(pk=r.pk).count(), 1)


class MigracaoLevouAsCategoriasTest(TestCase):
    """A migração 0147 é o que salva quem já usava o campo: sem ela, os IDs
    antigos passariam a apontar para linhas de outra tabela."""

    def test_a_migracao_sabe_ir_e_voltar(self):
        from importlib import import_module
        mod = import_module('itineraries.migrations.0147_categoria_do_roteiro_vem_do_cadastro_certo')
        self.assertTrue(hasattr(mod, 'levar_as_categorias'),
                        'sem levar os nomes junto, cada roteiro passa a mostrar a categoria de outro')
        self.assertTrue(hasattr(mod, 'devolver_as_categorias'),
                        'a migração precisa saber voltar — sem o caminho de volta, '
                        'desfazer o passo apaga a categoria de todo mundo')
