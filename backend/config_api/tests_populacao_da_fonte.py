"""A POPULAÇÃO COPIADA — o que a fez aparecer na tela, e o que a impede de voltar.

Escrever "porto" no campo de cidade abria uma lista com DOZE "Porto Alegre"
antes do Porto: são doze cidades brasileiras diferentes com esse nome (Roraima,
Paraná, Acre, Bahia, Pará, Maranhão…), e todas estavam com os 1.488.252
habitantes do Rio Grande do Sul. Como a população é o desempate da busca, todo
vilarejo homônimo virava cidade grande.

Aqui estão as três coisas que precisavam ser verdade:
  1. o importador grava a população da PRÓPRIA linha da fonte (os dois
     caminhos, e a sequência que o deploy usa);
  2. a conferência acha e conserta o que já está errado;
  3. o sinal barato denuncia a cópia sem baixar nada.
"""
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from .models import ConfigCity, ConfigCountry, ConfigState
from .populacaoDaFonte import _da_fonte, conferir, grupos_suspeitos, indices_da_fonte


def linha(nome, sigla, admin1, pop, lat, lon):
    """Uma linha do GeoNames, nas colunas que importam."""
    c = [''] * 19
    c[1] = c[2] = nome
    c[4], c[5] = str(lat), str(lon)
    c[6], c[7] = 'P', 'PPL'
    c[8] = sigla
    c[10] = admin1
    c[14] = str(pop)
    return c


class ImportadorGravaAPopulacaoDaPropriaLinhaTest(TestCase):
    """O importador não copia — e os três caminhos têm de provar isso.

    Não foi ele que estragou o catálogo (o estrago é de uma passagem avulsa, de
    antes), mas é ele que roda no deploy: se um dia passar a copiar, é aqui que
    aparece.
    """

    def setUp(self):
        pt = ConfigCountry.objects.create(name='Portugal', code='PT')
        ConfigState.objects.create(country=pt, name='Distrito de Beja', code='03')
        ConfigState.objects.create(country=pt, name='Distrito de Santarém', code='18')
        # Mesmo nome, estados diferentes, populações MUITO diferentes.
        self.linhas = [linha('Aldeia Nova', 'PT', '03', 4040, 37.92603, -7.40804),
                       linha('Aldeia Nova', 'PT', '18', 238, 39.72256, -8.61586)]
        self.divisoes = {'PT.03': 'distrito de beja', 'PT.18': 'distrito de santarem'}
        self.Cmd = __import__('config_api.management.commands.importar_cidades_do_mundo',
                              fromlist=['Command']).Command
        self.esperado = {'Distrito de Beja': 4040, 'Distrito de Santarém': 238}

    def _saiu(self):
        return dict(ConfigCity.objects.filter(name_ascii='aldeia nova')
                    .values_list('state__name', 'populacao'))

    def _rodar(self, linhas, **extra):
        with patch.object(self.Cmd, '_linhas', lambda s, fonte: iter(linhas)), \
             patch.object(self.Cmd, '_mapa_de_divisoes', lambda s: self.divisoes):
            call_command('importar_cidades_do_mundo', so='PT', verbosity=0, **extra)

    def test_o_caminho_de_todo_dia(self):
        self._rodar(self.linhas)
        self.assertEqual(self._saiu(), self.esperado)

    def test_o_caminho_do_planeta(self):
        """Outro caminho, outro código: o arquivo é separado por país antes."""
        self._rodar(self.linhas, planeta=True)
        self.assertEqual(self._saiu(), self.esperado)

    def test_a_sequencia_QUE_O_DEPLOY_USA(self):
        """Primeiro o `cities500` (que só tem a grande), depois o planeta."""
        self._rodar([self.linhas[0]])
        self._rodar(self.linhas, planeta=True)
        self.assertEqual(self._saiu(), self.esperado)


class ConferirContraAFonteTest(TestCase):
    def setUp(self):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.rs = ConfigState.objects.create(country=br, name='Rio Grande do Sul', code='RS')
        self.ac = ConfigState.objects.create(country=br, name='Acre', code='AC')
        # O caso real: a grande e uma homônima minúscula com a população dela.
        self.grande = ConfigCity.objects.create(
            state=self.rs, name='Porto Alegre', populacao=1_488_252,
            latitude=-30.0325, longitude=-51.2304)
        self.vilarejo = ConfigCity.objects.create(
            state=self.ac, name='Pôrto Alegre', populacao=1_488_252,
            latitude=-8.41667, longitude=-70.75)
        self.fonte = [linha('Porto Alegre', 'BR', 'RS', 1_488_252, -30.0325, -51.2304)]

    def test_a_grande_fica_e_o_vilarejo_zera(self):
        conta = conferir(self.fonte)
        self.grande.refresh_from_db()
        self.vilarejo.refresh_from_db()
        self.assertEqual(self.grande.populacao, 1_488_252, 'a cidade de verdade não pode ser tocada')
        self.assertEqual(self.vilarejo.populacao, 0, 'a fonte não conhece este lugar')
        self.assertEqual((conta['ja_certas'], conta['zeradas']), (1, 0 + 1))

    def test_corrige_para_o_valor_da_fonte_quando_a_coordenada_bate(self):
        self.grande.populacao = 999
        self.grande.save()
        conferir([linha('Porto Alegre', 'BR', 'RS', 1_488_252, -30.0325, -51.2304)])
        self.grande.refresh_from_db()
        self.assertEqual(self.grande.populacao, 1_488_252)

    def test_o_NOME_NAO_confirma_quem_tem_coordenada(self):
        """A sutileza inteira está aqui.

        O nome é justamente o que foi copiado: procurar "Porto Alegre" na fonte
        acha a do Rio Grande do Sul e confirmaria as onze homônimas — que é o
        erro, não a correção. Quem tem coordenada é julgado só pela coordenada.
        """
        conferir(self.fonte)
        self.vilarejo.refresh_from_db()
        self.assertEqual(self.vilarejo.populacao, 0)

    def test_sem_coordenada_o_nome_unico_vale(self):
        """A cidade antiga do catálogo não tem coordenada; se o nome é único no
        país, a fonte diz de quem se trata."""
        antiga = ConfigCity.objects.create(state=self.rs, name='Pelotas', populacao=340_000)
        conferir([linha('Pelotas', 'BR', 'RS', 343_132, -31.7719, -52.3425)])
        antiga.refresh_from_db()
        self.assertEqual(antiga.populacao, 343_132)

    def test_sem_coordenada_e_com_nome_repetido_NAO_MUDA(self):
        """Sem coordenada não há prova de que o lugar seja pequeno.

        Duas "Santa Maria" no país e nenhuma coordenada: não dá para saber de
        qual se trata — e não saber não autoriza a zerar. Aqui só se sobe.
        """
        antiga = ConfigCity.objects.create(state=self.rs, name='Santa Maria', populacao=900_000)
        conferir([linha('Santa Maria', 'BR', 'RS', 261_031, -29.6842, -53.8069),
                  linha('Santa Maria', 'BR', 'AC', 1_200, -8.0, -70.0)])
        antiga.refresh_from_db()
        self.assertEqual(antiga.populacao, 900_000)

    def test_nao_mexe_em_quem_diz_menos_de_500(self):
        """Abaixo de 500 a fonte padrão não conhece ninguém, então não pode
        contradizer — e o número está abaixo de qualquer decisão do sistema."""
        pequena = ConfigCity.objects.create(state=self.ac, name='Vila Pequena', populacao=166,
                                            latitude=-9.1, longitude=-70.1)
        conferir(self.fonte)
        pequena.refresh_from_db()
        self.assertEqual(pequena.populacao, 166)

    def test_conferir_sem_aplicar_nao_grava(self):
        conta = conferir(self.fonte, aplicar=False)
        self.vilarejo.refresh_from_db()
        self.assertEqual(self.vilarejo.populacao, 1_488_252)
        self.assertEqual(conta['zeradas'], 1)

    def test_rodar_duas_vezes_nao_muda_mais_nada(self):
        conferir(self.fonte)
        segunda = conferir(self.fonte)
        self.assertEqual(segunda['corrigidas'], 0)
        self.assertEqual(segunda['zeradas'], 0)

    def test_nome_ambiguo_na_fonte_nao_confirma(self):
        grade, por_nome = indices_da_fonte(
            [linha('Aldeia Nova', 'PT', '03', 4040, 1.0, 2.0),
             linha('Aldeia Nova', 'PT', '18', 238, 3.0, 4.0)])
        self.assertEqual({pop for _, _, pop in por_nome[('PT', 'aldeia nova')]}, {4040, 238},
                         'o nome sozinho não diz de qual das duas se trata')
        self.assertEqual(len(por_nome[('PT', 'aldeia nova')]), 2, 'são dois LUGARES')
        self.assertEqual(_da_fonte(grade, 'PT', 1.0, 2.0, 'aldeia nova')[2], 4040)

    def test_A_COORDENADA_NAO_PRECISA_SER_IDENTICA(self):
        """O erro que zerou Porto Alegre do Rio Grande do Sul.

        A coordenada da cidade no catálogo veio do geocodificador
        (-30,0324999); a do GeoNames é -30,03306. Sessenta metros. Cobrando
        igualdade exata, a fonte "não conhecia" a maior cidade do estado e a
        população dela ia a zero — junto com a de toda cidade antiga do
        cadastro, que é justamente a que os roteiros usam.
        """
        self.grande.latitude, self.grande.longitude = -30.0324999, -51.2303767
        self.grande.populacao = 1_488_252
        self.grande.save()
        conferir([linha('Porto Alegre', 'BR', 'RS', 1_488_252, -30.03306, -51.23)])
        self.grande.refresh_from_db()
        self.assertEqual(self.grande.populacao, 1_488_252)

    def test_mas_o_homonimo_a_dois_mil_quilometros_continua_zerando(self):
        conferir([linha('Porto Alegre', 'BR', 'RS', 1_488_252, -30.03306, -51.23)])
        self.vilarejo.refresh_from_db()
        self.assertEqual(self.vilarejo.populacao, 0)

    def test_quem_ja_estava_em_zero_so_pode_SUBIR(self):
        """É o que permite desfazer um zeramento errado: a passagem seguinte
        devolve o número quando a fonte confirma o lugar."""
        self.grande.populacao = 0
        self.grande.save()
        conferir([linha('Porto Alegre', 'BR', 'RS', 1_488_252, -30.0325, -51.2304)])
        self.grande.refresh_from_db()
        self.assertEqual(self.grande.populacao, 1_488_252)

    def test_quem_ja_estava_em_zero_e_a_fonte_nao_conhece_fica_em_zero(self):
        perdida = ConfigCity.objects.create(state=self.ac, name='Vila Perdida', populacao=0,
                                            latitude=-9.9, longitude=-70.9)
        conferir(self.fonte)
        perdida.refresh_from_db()
        self.assertEqual(perdida.populacao, 0)


class SinalBaratoTest(TestCase):
    """O que decide se vale baixar a fonte — sem baixar nada."""

    def setUp(self):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.estados = [ConfigState.objects.create(country=br, name=f'Estado {i}')
                        for i in range(4)]

    def _cidades(self, quantas, pop, com_coordenada=True):
        for i in range(quantas):
            ConfigCity.objects.create(state=self.estados[i], name='Porto Alegre', populacao=pop,
                                      latitude=(-20.0 - i) if com_coordenada else None,
                                      longitude=(-50.0 - i) if com_coordenada else None)

    def test_tres_com_a_mesma_populacao_denunciam(self):
        self._cidades(3, 1_488_252)
        self.assertEqual(grupos_suspeitos(), 1)

    def test_duas_podem_ser_coincidencia(self):
        self._cidades(2, 1_488_252)
        self.assertEqual(grupos_suspeitos(), 0)

    def test_populacao_pequena_nao_conta(self):
        self._cidades(4, 12)
        self.assertEqual(grupos_suspeitos(), 0)

    def test_cidade_SEM_COORDENADA_nao_acende_o_sinal(self):
        """A pergunta do sinal é "há trabalho que eu consiga fazer?".

        Sem coordenada esta conferência nunca zera (não há prova de que o lugar
        seja pequeno), então contá-las deixaria o sinal aceso para sempre e a
        etapa baixaria a fonte em toda subida sem poder mudar nada.
        """
        self._cidades(4, 1_488_252, com_coordenada=False)
        self.assertEqual(grupos_suspeitos(), 0)

    def test_catalogo_limpo_nao_pede_nada(self):
        for i, pop in enumerate((1_488_252, 40_000, 3_000)):
            ConfigCity.objects.create(state=self.estados[i], name='Porto Alegre', populacao=pop,
                                      latitude=-20.0 - i, longitude=-50.0 - i)
        self.assertEqual(grupos_suspeitos(), 0)


class SoOPontoNaoBastaTest(TestCase):
    """PERTO NÃO É O MESMO LUGAR — e trocar um erro pelo contrário seria fácil.

    O catálogo tem 3,4 milhões de lugares; a fonte tem 235 mil. Aceitar a
    população de qualquer lugar da fonte a um quilômetro faria todo vilarejo
    herdar a da cidade vizinha — o mesmo estrago que se está consertando, na
    direção contrária. O que diz que os dois pontos são a mesma coisa é o nome.
    """

    def setUp(self):
        br = ConfigCountry.objects.create(name='Brasil', code='BR')
        self.sp = ConfigState.objects.create(country=br, name='São Paulo', code='SP')

    def test_o_vizinho_de_outro_nome_nao_empresta_a_populacao(self):
        vizinho = ConfigCity.objects.create(state=self.sp, name='Vila do Sossego',
                                            populacao=0, latitude=-23.5506, longitude=-46.6400)
        conferir([linha('São Paulo', 'BR', 'SP', 12_400_232, -23.5505, -46.6333)])
        vizinho.refresh_from_db()
        self.assertEqual(vizinho.populacao, 0, 'está a 700 m, mas não é a mesma cidade')

    def test_o_mesmo_nome_no_mesmo_ponto_vale(self):
        cidade = ConfigCity.objects.create(state=self.sp, name='São Paulo', populacao=0,
                                           latitude=-23.5505, longitude=-46.6333)
        conferir([linha('São Paulo', 'BR', 'SP', 12_400_232, -23.5505, -46.6333)])
        cidade.refresh_from_db()
        self.assertEqual(cidade.populacao, 12_400_232)

    def test_o_APELIDO_conta_porque_o_catalogo_esta_em_portugues(self):
        """"Munique" não é "Munich" — e a coluna `aliases` existe para isto."""
        de = ConfigCountry.objects.create(name='Alemanha', code='DE')
        baviera = ConfigState.objects.create(country=de, name='Baviera', code='BY')
        munique = ConfigCity.objects.create(state=baviera, name='Munique', populacao=0,
                                            latitude=48.1374, longitude=11.5755)
        ConfigCity.objects.filter(id=munique.id).update(aliases='munich munchen')
        conferir([linha('Munich', 'DE', 'BY', 1_260_391, 48.1374, 11.5755)])
        munique.refresh_from_db()
        self.assertEqual(munique.populacao, 1_260_391)


class ACidadeANTIGADOCATALOGONaoPodeIrAZeroTest(TestCase):
    """MUNIQUE, LISBOA, PEQUIM E NOVA YORK FORAM A ZERO DE UMA VEZ.

    As cidades antigas do catálogo — as que os roteiros usam — **não têm
    coordenada**, e o nome principal delas está em PORTUGUÊS. "munique" não
    existe no GeoNames, que a chama de "Munich". Zerando tudo o que o nome não
    confirmasse, as quatro cidades mais usadas do sistema perderam a população
    ao mesmo tempo — e com ela o desempate que faz a busca achá-las.

    A regra que ficou: sem coordenada, **só se sobe**. Não saber o tamanho de um
    lugar não é o mesmo que saber que ele é pequeno; quem prova isso é a
    coordenada, dizendo que a fonte não tem nada ali.
    """

    def setUp(self):
        de = ConfigCountry.objects.create(name='Alemanha', code='DE')
        self.baviera = ConfigState.objects.create(country=de, name='Baviera', code='BY')

    def test_o_nome_em_portugues_sem_coordenada_nao_zera(self):
        munique = ConfigCity.objects.create(state=self.baviera, name='Munique',
                                            populacao=1_505_005)
        conferir([linha('Munich', 'DE', 'BY', 1_505_005, 48.13743, 11.57549)])
        munique.refresh_from_db()
        self.assertEqual(munique.populacao, 1_505_005)

    def test_e_o_OUTRO_NOME_devolve_o_numero_a_quem_esta_em_zero(self):
        """É o que desfaz um zeramento errado: "munich" está guardado como
        outro nome de Munique, e é por ele que a fonte a reconhece."""
        from .models import ConfigPlaceName
        munique = ConfigCity.objects.create(state=self.baviera, name='Munique', populacao=0)
        ConfigPlaceName.objects.create(city=munique, name='Munich', name_ascii='munich',
                                       fonte='renomeacao')
        conferir([linha('Munich', 'DE', 'BY', 1_505_005, 48.13743, 11.57549)])
        munique.refresh_from_db()
        self.assertEqual(munique.populacao, 1_505_005)

    def test_o_RUIDO_do_geonames_nao_estraga_a_resposta(self):
        """Pequim tem "Beixin" entre os nomes alternativos — que é outra cidade
        chinesa. Perguntando por TODOS os nomes, as duas apareciam, a resposta
        virava ambígua e Pequim ficava sem população. Só o nome principal e o
        nome anterior (o que o catálogo tinha antes da tradução) respondem."""
        from .models import ConfigPlaceName
        cn = ConfigCountry.objects.create(name='China', code='CN')
        pequim = ConfigCity.objects.create(
            state=ConfigState.objects.create(country=cn, name='Pequim'),
            name='Pequim', populacao=0)
        ConfigPlaceName.objects.create(city=pequim, name='Beijing', name_ascii='beijing',
                                       fonte='renomeacao')
        ConfigPlaceName.objects.create(city=pequim, name='Beixin', name_ascii='beixin',
                                       fonte='geonames')
        conferir([linha('Beijing', 'CN', '22', 18_960_744, 39.9075, 116.39723),
                  linha('Beixin', 'CN', '04', 0, 31.8251, 121.5088)])
        pequim.refresh_from_db()
        self.assertEqual(pequim.populacao, 18_960_744)


class UmLugarAlimentaUmaCidadeSoTest(TestCase):
    """SETE "ACHADINHA" EM CABO VERDE, E UMA LINHA SÓ NA FONTE.

    Em país pequeno os cinquenta quilômetros do casamento por nome cobrem o país
    inteiro: as sete Achadinhas do catálogo casavam todas com a única Achadinha
    da fonte e ficavam com os mesmos 7.359 habitantes — que é exatamente a cópia
    que se está desfazendo, agora feita pela própria correção.

    A mais próxima é aquele lugar. As outras são outros lugares, e a fonte não
    as conhece.
    """

    def setUp(self):
        cv = ConfigCountry.objects.create(name='Cabo Verde', code='CV')
        self.ilha = ConfigState.objects.create(country=cv, name='São Nicolau')
        self.perto = ConfigCity.objects.create(state=self.ilha, name='Achadinha',
                                               populacao=7359, latitude=16.62, longitude=-24.30)
        outra = ConfigCity.objects.create(state=self.ilha, name='Achadinha de Cima',
                                          populacao=7359, latitude=16.70, longitude=-24.35)
        ConfigCity.objects.filter(id=outra.id).update(name_ascii='achadinha')
        self.longe = outra

    def test_a_mais_perto_fica_com_o_numero(self):
        conferir([linha('Achadinha', 'CV', '', 7359, 16.6202, -24.3001)])
        self.perto.refresh_from_db()
        self.assertEqual(self.perto.populacao, 7359)

    def test_a_outra_vai_a_zero(self):
        conferir([linha('Achadinha', 'CV', '', 7359, 16.6202, -24.3001)])
        self.longe.refresh_from_db()
        self.assertEqual(self.longe.populacao, 0, 'não é o mesmo lugar')
