"""ACHAR A CIDADE EM MILISSEGUNDOS — e continuar achando a certa.

A busca do campo de cidade era um `LIKE '%texto%'` sobre 3,4 milhões de linhas,
mais o mesmo LIKE nos apelidos, mais dois JOINs com LIKE: 1,3 segundo por
tecla. `config_api/buscaDeCidade.py` troca isso por camadas.

Velocidade sem resposta certa não serve, então o que estes testes cobram é a
RESPOSTA — inclusive os quatro casos que a otimização quebrou no caminho e que
só apareceram comparando o resultado novo com o antigo, cidade por cidade.
"""
from django.test import TestCase

from .buscaDeCidade import faixa_do_prefixo, ids_das_cidades
from .models import ConfigCity, ConfigCountry, ConfigPlaceName, ConfigState


class BuscaEmCamadasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        de = ConfigCountry.objects.create(name='Alemanha', code='DE')
        rj = ConfigState.objects.create(country=br, name='Rio de Janeiro', code='RJ')
        rs = ConfigState.objects.create(country=br, name='Rio Grande do Sul', code='RS')
        pr = ConfigState.objects.create(country=br, name='Paraná', code='PR')
        porto_d = ConfigState.objects.create(country=pt, name='Distrito do Porto', code='13')
        baviera = ConfigState.objects.create(country=de, name='Baviera', code='BY')

        # Uma cidade grande com nome de duas palavras e uma palavrinha no meio.
        cls.rio = ConfigCity.objects.create(state=rj, name='Rio de Janeiro', populacao=6_700_000)
        cls.foz = ConfigCity.objects.create(state=pr, name='Foz do Iguaçu', populacao=250_000)
        cls.porto = ConfigCity.objects.create(state=porto_d, name='Porto', populacao=250_000)
        cls.porto_alegre = ConfigCity.objects.create(state=rs, name='Porto Alegre', populacao=1_400_000)
        cls.munique = ConfigCity.objects.create(state=baviera, name='Munique', populacao=1_500_000)
        # O vilarejo: sem população no cadastro e com o nome no MEIO. Só a
        # última camada o acha — e é por isso que ela existe.
        cls.vilarejo = ConfigCity.objects.create(state=rs, name='Vila do Sossego', populacao=0)
        # Um homônimo minúsculo, para o desempate por população aparecer.
        ConfigCity.objects.create(state=rs, name='Munique do Sul', populacao=300)
        ConfigPlaceName.objects.create(city=cls.munique, name='Munich', name_ascii='munich')

    def buscar(self, q, limite=60):
        from .textsearch import search_terms
        base = ConfigCity.objects.all()
        ids = ids_das_cidades(search_terms(q), base, limite=limite)
        porId = {c.id: c for c in ConfigCity.objects.filter(id__in=ids)}
        return [porId[i].name for i in ids if i in porId]

    # ── o que a busca tem de achar ───────────────────────────────────────────
    def test_o_nome_exato_entra_na_frente(self):
        """"rio de janeiro" abria em "Demétrio Ribeiro": a cidade exata existia,
        a busca parava na primeira camada por causa disso — e a camada não a
        tinha, porque "de" não é prefixo de nada."""
        self.assertEqual(self.buscar('rio de janeiro')[0], 'Rio de Janeiro')

    def test_palavrinha_no_meio_do_nome(self):
        """"foz do iguacu": o "do" não é prefixo e não é estado nenhum."""
        self.assertIn('Foz do Iguaçu', self.buscar('foz do iguacu'))

    def test_o_prefixo_acha(self):
        self.assertIn('Munique', self.buscar('muni'))

    def test_o_qualificador_e_o_pais(self):
        """"porto portugal": o segundo termo descreve o PAÍS, e vira lista de
        ids de estado em vez de JOIN."""
        achados = self.buscar('porto portugal')
        self.assertIn('Porto', achados)
        self.assertNotIn('Porto Alegre', achados, 'o Porto Alegre não é de Portugal')

    def test_a_sigla_do_pais_tambem_qualifica(self):
        self.assertIn('Porto', self.buscar('porto pt'))

    def test_a_sigla_do_estado_tambem_qualifica(self):
        self.assertIn('Porto Alegre', self.buscar('porto alegre rs'))

    def test_o_outro_nome_acha(self):
        """"Munich" é outro nome de Munique (tabela `ConfigPlaceName`)."""
        self.assertIn('Munique', self.buscar('munich'))

    def test_a_ultima_camada_acha_o_vilarejo_pelo_meio_do_nome(self):
        """Sem população no cadastro e com o termo no meio: nenhuma das duas
        primeiras camadas o alcança. A varredura existe para isto."""
        self.assertIn('Vila do Sossego', self.buscar('sossego'))

    def test_o_maior_vem_primeiro_entre_homonimos(self):
        achados = self.buscar('munique')
        self.assertEqual(achados[0], 'Munique')

    def test_termo_que_nao_existe_devolve_vazio(self):
        self.assertEqual(self.buscar('zzzzqx'), [])

    # ── a mecânica que dá a velocidade ───────────────────────────────────────
    def test_a_faixa_do_prefixo_e_o_que_usa_o_indice(self):
        """`LIKE 'mun%'` não usa índice em SQLite nem em PostgreSQL; a FAIXA
        usa. As duas têm de dar a mesma resposta."""
        porFaixa = set(ConfigCity.objects.filter(faixa_do_prefixo('name_ascii', 'muni'))
                       .values_list('name', flat=True))
        porLike = set(ConfigCity.objects.filter(name_ascii__startswith='muni')
                      .values_list('name', flat=True))
        self.assertEqual(porFaixa, porLike)
        self.assertIn('Munique', porFaixa)

    def varreduras_de(self, q, termo):
        """As consultas que varrem a tabela de cidades inteira, nesta busca.

        A camada do meio do nome também usa `LIKE '%termo%'`, mas sempre com o
        piso de população junto; a varredura é a que vem sem ele.
        """
        from django.test.utils import CaptureQueriesContext
        from django.db import connection

        with CaptureQueriesContext(connection) as consultas:
            self.buscar(q)
        return [c['sql'] for c in consultas.captured_queries
                if 'configcity' in c['sql'].lower()
                and f"%{termo}%" in c['sql']
                and 'populacao' not in c['sql'].split('ORDER BY')[0].lower()]

    def test_a_varredura_NAO_acontece_quando_o_nome_existe(self):
        """O nome inteiro sai pelo atalho, sem varrer nada."""
        self.assertEqual(self.varreduras_de('munique', 'munique'), [])

    def test_a_varredura_NAO_acontece_QUANDO_O_PREFIXO_JA_ACHOU(self):
        """Este é o que separa 32 ms de 1,3 segundo.

        "muniq" não é nome de cidade nenhuma, então não há atalho — mas o
        prefixo acha. O critério da última camada é "ACHOU ALGO?", e não "a
        lista encheu?": com o segundo, achar duas cidades entre as sessenta
        vagas mandava varrer os 3,4 milhões para completar o resto.

        (O teste que eu escrevi primeiro usava "munique" e passava com o
        critério errado: o atalho do nome exato devolve antes, e a linha sob
        julgamento nunca era executada.)
        """
        self.assertTrue(self.buscar('muniq'), 'o prefixo tem de achar')
        self.assertEqual(self.varreduras_de('muniq', 'muniq'), [])

    def test_a_varredura_ACONTECE_quando_nada_foi_achado(self):
        """E a rede de segurança tem de estar armada: o vilarejo pelo meio do
        nome só aparece por ela."""
        self.assertTrue(self.varreduras_de('sossego', 'sossego'),
                        'a última camada deveria ter entrado')

    # ── a mesma pergunta, na forma que cada banco entende ────────────────────
    def test_no_postgresql_o_prefixo_vira_LIKE_e_nao_faixa(self):
        """A FAIXA SERIA ERRADA EM PRODUÇÃO, e isto é o que impede de mandá-la.

        No PostgreSQL, `<` e `>=` comparam pela COLLATION do banco, não byte a
        byte: fora do locale C a faixa deixa de significar "começa com" — pode
        trazer o que não começa e, se o caractere do topo for ignorado na
        comparação, não trazer nada. Lá vai `LIKE 'mun%'`, que não depende de
        collation e é atendido pelo índice de trigramas da migração 0148.

        Aqui não há PostgreSQL para medir (o desenvolvimento é SQLite), então o
        que se cobra é a FORMA da consulta.
        """
        from unittest.mock import patch

        from django.db import DEFAULT_DB_ALIAS, connections

        conexao = connections[DEFAULT_DB_ALIAS]
        with patch.object(type(conexao), 'vendor', 'postgresql'):
            sql_pg = str(ConfigCity.objects.filter(faixa_do_prefixo('name_ascii', 'mun')).query)
        sql_sqlite = str(ConfigCity.objects.filter(faixa_do_prefixo('name_ascii', 'mun')).query)

        self.assertIn('LIKE', sql_pg)
        self.assertNotIn('>=', sql_pg, 'a faixa não pode ir para o PostgreSQL')
        self.assertIn('>=', sql_sqlite)
        self.assertNotIn('LIKE', sql_sqlite, 'no SQLite o LIKE não usa índice nenhum')
