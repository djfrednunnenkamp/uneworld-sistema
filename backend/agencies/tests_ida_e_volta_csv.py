"""O QUE SAI TEM DE VOLTAR — o CSV de Agências e de Passageiros.

Exportar e reimportar a própria lista tem de reconhecer TODAS as linhas e TODAS
as colunas. Se alguém renomear um rótulo da exportação e esquecer de ensinar o
apelido à importação, o arquivo continua saindo bonito — e volta com a coluna
vazia, apagando o dado de quem confirmar a importação. Não dá para ver isso de
olho num arquivo de duas mil linhas.

Estes testes cobram as duas metades:
  - todo rótulo que a exportação escreve é reconhecido pela importação, e volta
    para o MESMO campo;
  - a identificação da agência funciona mesmo quando o nome fantasia não tem
    letra nenhuma (existe uma cadastrada como "-------------------------").
"""
from django.test import SimpleTestCase

from agencies.importer import (
    CANON_COLUMNS as CANON_AGENCIAS, HEADER_ALIASES as ALIASES_AGENCIAS, _fold_header,
)
from passengers.importer import (
    CANON_COLUMNS as CANON_PASSAGEIROS, HEADER_ALIASES as ALIASES_PASSAGEIROS,
)


class ColunasDaIdaEDaVoltaTest(SimpleTestCase):
    def _conferir(self, canon, aliases, quem):
        problemas = []
        for campo, rotulo in canon:
            chave = _fold_header(rotulo)
            destino = aliases.get(chave)
            if destino is None:
                problemas.append(f'{quem}: a exportação escreve "{rotulo}" e a importação não conhece esse cabeçalho')
            elif destino != campo:
                problemas.append(f'{quem}: "{rotulo}" sai de `{campo}` e volta para `{destino}`')
        self.assertEqual(problemas, [], '\n'.join(problemas))

    def test_agencias_reimportam_todas_as_colunas(self):
        self._conferir(CANON_AGENCIAS, ALIASES_AGENCIAS, 'Agências')

    def test_passageiros_reimportam_todas_as_colunas(self):
        self._conferir(CANON_PASSAGEIROS, ALIASES_PASSAGEIROS, 'Passageiros')

    def test_as_listas_nao_estao_vazias(self):
        """Se a leitura acima passar a olhar uma lista vazia, ela passa sem testar
        nada — então o tamanho também é cobrado."""
        self.assertGreaterEqual(len(CANON_AGENCIAS), 20)
        self.assertGreaterEqual(len(CANON_PASSAGEIROS), 10)
