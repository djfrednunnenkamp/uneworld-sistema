"""NOME SEM ESSÊNCIA — a agência que não se reconhecia.

Existe agência cadastrada com o nome fantasia "-------------------------". A
chave de comparação tira pontuação, então esse nome virava VAZIO; sem ele, o
e-mail sozinho não identifica (o mesmo e-mail aparece em filiais da mesma rede),
e exportar a lista e reimportá-la CRIAVA uma segunda agência.

A saída é a razão social: quando o nome fantasia não tem essência, quem
identifica é ela.
"""
from django.test import SimpleTestCase

from agencies.importer import name_key, email_name_key


class NomeSemEssenciaTest(SimpleTestCase):
    def test_nome_normal_continua_igual(self):
        self.assertEqual(name_key('MECATUR VIAGENS LTDA'), name_key('Mecatur Viagens'))
        # Duas filiais continuam diferentes.
        self.assertNotEqual(name_key('KAYSER VIAGENS - UNIDADE FELIZ'),
                            name_key('KAYSER VIAGENS - UNIDADE NOVA PETRÓPOLIS'))

    def test_nome_só_de_pontuação_usa_a_razão_social(self):
        self.assertEqual(name_key('-------------------------', 'Portal Turístico Ltda'),
                         name_key('Portal Turístico'))

    def test_sem_razão_social_a_chave_fica_vazia(self):
        """Sem nada para identificar, a chave é vazia — e o importador sabe que
        não pode casar por ela."""
        self.assertEqual(name_key('----', ''), '')
        self.assertEqual(email_name_key('a@b.com', '----', ''), '')

    def test_a_linha_volta_a_se_identificar_pelo_e_mail_e_nome(self):
        chave = email_name_key('turistico.portal@gmail.com', '-------------------------',
                               'Portal Turístico Ltda')
        self.assertTrue(chave)
        # A mesma agência, escrita dos dois jeitos, dá a mesma chave.
        self.assertEqual(chave, email_name_key('turistico.portal@gmail.com', 'Portal Turístico', ''))
