"""A categoria vem de um cadastro SÓ: Configurações › Categorias do Roteiro.

Eram dois. O roteiro lia `ConfigListCategory` — o cadastro que a tela chamava de
"Categoria de Acomodações" e que alimentava a categoria da LISTA de passageiros
—, enquanto a tela "Categorias de Roteiro" existia, deixava cadastrar e não era
lida por nada: quem criava a categoria não a via aparecer no roteiro. Os dois
classificavam a mesma coisa (a viagem), e a lista, que nasce do roteiro, já
herdava a categoria dele.

O que estes testes cobram:
  - a chave do roteiro aponta para o cadastro que sobrou;
  - o cadastro juntado não existe mais — nem a tabela, nem a rota;
  - as migrações sabem ir e voltar: trocar o destino da chave sem levar os nomes
    faria cada roteiro aparecer com a categoria de outro.
"""
from django.apps import apps
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from config_api.models import ConfigItineraryCategory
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

    def test_o_cadastro_juntado_nao_existe_mais(self):
        """Duas telas para a mesma ideia divergem no primeiro cadastro novo, e
        ninguém sabe em qual escrever. A tabela e a rota saíram junto."""
        tabelas = {m.__name__ for m in apps.get_models()}
        self.assertNotIn('ConfigListCategory', tabelas)
        with self.assertRaises(NoReverseMatch):
            reverse('listcategory-list')

    def test_apagar_a_categoria_nao_leva_o_roteiro_junto(self):
        # Nome inventado de propósito: a junção trouxe os padrões antigos
        # ("Internacional", "Nacional") para este cadastro.
        cat = ConfigItineraryCategory.objects.create(name='Categoria de teste')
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
        juncao = import_module('config_api.migrations.0140_categoria_unica_do_roteiro')
        self.assertTrue(hasattr(juncao, 'juntar_os_dois_cadastros'),
                        'os nomes do cadastro antigo têm de subir para o que ficou, '
                        'senão quem usava aquelas categorias fica sem elas na lista')
        self.assertTrue(hasattr(juncao, 'separar_de_novo'))
        self.assertTrue(hasattr(mod, 'levar_as_categorias'),
                        'sem levar os nomes junto, cada roteiro passa a mostrar a categoria de outro')
        self.assertTrue(hasattr(mod, 'devolver_as_categorias'),
                        'a migração precisa saber voltar — sem o caminho de volta, '
                        'desfazer o passo apaga a categoria de todo mundo')
