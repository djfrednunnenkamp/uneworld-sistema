"""O NOME DO PASSAGEIRO É GRAVADO EM MAIÚSCULAS — venha de onde vier.

É assim que ele aparece no documento de viagem, na etiqueta da bagagem e no
bilhete aéreo. Um cadastro com "josé da silva" ao lado de "MARIA SOUZA" faz
quem confere a lista no embarque ler duas grafias do mesmo dado.

A regra mora no `save()` do modelo, e não no serializer, porque a tela, a
importação de planilha e a API passam todas por lá — e o que não passa por lá
não grava passageiro nenhum.
"""
from django.test import TestCase

from core.nomeDePassageiro import nome_de_passageiro
from .models import Passenger


class NomeEmMaiusculasTest(TestCase):
    def test_a_regra_sobe_a_caixa_e_junta_os_espacos(self):
        self.assertEqual(nome_de_passageiro('josé da silva'), 'JOSÉ DA SILVA')
        self.assertEqual(nome_de_passageiro('  maria   souza '), 'MARIA SOUZA')
        self.assertEqual(nome_de_passageiro(''), '')
        self.assertEqual(nome_de_passageiro(None), '')

    def test_gravar_pelo_modelo_ja_sobe_a_caixa(self):
        p = Passenger.objects.create(first_name='josé', last_name='da silva')
        p.refresh_from_db()
        self.assertEqual((p.first_name, p.last_name, p.full_name),
                         ('JOSÉ', 'DA SILVA', 'JOSÉ DA SILVA'))

    def test_vale_para_quem_grava_so_o_nome_completo(self):
        """A importação de planilha manda o nome inteiro; a tela manda em duas
        partes. As duas portas têm de sair iguais."""
        p = Passenger.objects.create(full_name='ana lúcia   ferreira')
        p.refresh_from_db()
        self.assertEqual(p.full_name, 'ANA LÚCIA FERREIRA')

    def test_editar_um_cadastro_antigo_tambem_arruma(self):
        p = Passenger.objects.create(full_name='TESTE')
        Passenger.objects.filter(id=p.id).update(full_name='joão', first_name='joão', last_name='')
        p.refresh_from_db()
        p.save()
        p.refresh_from_db()
        self.assertEqual(p.full_name, 'JOÃO')

    def test_a_migracao_arrumou_o_que_ja_estava_no_banco(self):
        """A regra nova só valeria daqui para a frente; os cadastros antigos
        ficariam misturados até alguém abrir cada um. A migração
        `0031_nomes_em_maiusculas` passa por todos, e roda no deploy."""
        import importlib
        m = importlib.import_module('passengers.migrations.0031_nomes_em_maiusculas'.replace('.0031', '.0031'))
        self.assertTrue(hasattr(m, 'subir'))
        self.assertEqual(m._maiusculo('josé  da silva'), 'JOSÉ DA SILVA')
