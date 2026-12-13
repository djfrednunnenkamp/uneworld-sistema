"""O IMPORTADOR DE PAÍSES NÃO PODE DUPLICAR O PAÍS QUE MUDOU DE NOME.

Achado numa simulação de deploy sobre o banco do `main`: o catálogo tinha
"Swaziland" (SZ), a fonte passou a chamá-lo "Essuatíni", e o importador —
casando pelo NOME — criou um segundo SZ ao lado. A tradução para o português
acha o país pela sigla e, achando dois, pula: o "Swaziland" ficaria em inglês
para sempre, e o campo de país ofereceria o mesmo país duas vezes.

A sigla ISO é o que diz que é o mesmo país; o nome só decide quando não há
sigla.
"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from .models import ConfigContinent, ConfigCountry


class _Resposta:
    """O dublê da resposta HTTP. Precisa do `raise_for_status()`: o importador
    o chama e, sem ele, o `except` genérico das tentativas engolia o
    AttributeError e dormia 5, 10 e 15 segundos antes de desistir — cada teste
    levava meio minuto para falhar por um motivo que não era o testado."""
    ok = True

    def __init__(self, dados):
        self._dados = dados

    def raise_for_status(self):
        return None

    def json(self):
        return self._dados


def _fonte(*paises):
    """A fonte de países, no formato que o importador lê."""
    return [{'cca2': sigla, 'region': regiao,
             'name': {'common': ingles},
             'translations': {'por': {'common': portugues}}}
            for sigla, ingles, portugues, regiao in paises]


class ImportarPaisesTest(TestCase):
    def _rodar(self, fonte, **extra):
        saida = StringIO()
        with patch('requests.get', lambda *a, **k: _Resposta(fonte)):
            call_command('importar_paises', stdout=saida, **extra)
        return saida.getvalue()

    def test_o_pais_que_mudou_de_nome_NAO_e_duplicado(self):
        africa = ConfigContinent.objects.create(name='África')
        antigo = ConfigCountry.objects.create(name='Swaziland', code='SZ', continent=africa)
        self._rodar(_fonte(('SZ', 'Eswatini', 'Essuatíni', 'Africa')))
        self.assertEqual(ConfigCountry.objects.filter(code='SZ').count(), 1,
                         'o importador recriou o país ao lado do que já existia')
        self.assertTrue(ConfigCountry.objects.filter(id=antigo.id).exists(),
                        'a linha que já existia (e que os roteiros usam) tem de ser a que fica')

    def test_a_sigla_vale_mesmo_em_minusculas_no_catalogo(self):
        ConfigCountry.objects.create(name='Brazil', code='br')
        self._rodar(_fonte(('BR', 'Brazil', 'Brasil', 'Americas')))
        self.assertEqual(ConfigCountry.objects.filter(code__iexact='BR').count(), 1)

    def test_pais_novo_de_verdade_e_criado_com_o_nome_em_portugues(self):
        self._rodar(_fonte(('CZ', 'Czechia', 'Tchéquia', 'Europe')))
        pais = ConfigCountry.objects.get(code='CZ')
        self.assertEqual(pais.name, 'Tchéquia')
        self.assertIsNotNone(pais.continent_id)

    def test_sem_sigla_o_nome_ainda_decide(self):
        """Linha da fonte sem `cca2` (não deveria existir, mas a regra tem de
        continuar de pé): aí só o nome pode dizer se o país já está lá."""
        ConfigCountry.objects.create(name='Lugar Sem Sigla', code='')
        self._rodar(_fonte(('', 'Lugar Sem Sigla', 'Lugar Sem Sigla', 'Europe')))
        self.assertEqual(ConfigCountry.objects.filter(name='Lugar Sem Sigla').count(), 1)

    def test_o_pais_existente_ganha_continente_se_nao_tinha(self):
        ConfigCountry.objects.create(name='Germany', code='DE')
        self._rodar(_fonte(('DE', 'Germany', 'Alemanha', 'Europe')))
        self.assertIsNotNone(ConfigCountry.objects.get(code='DE').continent_id)

    def test_conferir_nao_conta_como_faltando_o_pais_que_so_mudou_de_nome(self):
        ConfigCountry.objects.create(name='Swaziland', code='SZ')
        saida = self._rodar(_fonte(('SZ', 'Eswatini', 'Essuatíni', 'Africa')), conferir=True)
        self.assertIn('faltam 0 países', saida)
        self.assertEqual(ConfigCountry.objects.count(), 1)
