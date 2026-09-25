"""A MIGRAÇÃO DO CPF ÚNICO NÃO DERRUBA O SERVIDOR.

Deploy de 25/09/2026, no servidor de produção:

    · CPF 390.071.979-91: apagado de vez o passageiro #118 (estava na lixeira)
    psycopg2.errors.ObjectInUse: cannot CREATE INDEX "passengers_passenger"
    because it has pending trigger events

A migração apagava linhas e criava o índice na MESMA transação. O `DELETE`
deixa as checagens de chave estrangeira pendentes até o fim dela, e o Postgres
não constrói índice sobre uma tabela nesse estado. O SQLite não tem essa regra
— por isso passava no desenvolvimento. O `migrate` morreu, o `entrypoint.sh`
roda com `set -e`, o container foi junto, o sistema ficou fora do ar.

Estes testes travam as duas lições:

  1. limpeza e índice são DUAS migrações, porque são duas transações;
  2. o índice é uma melhoria de integridade e a subida do sistema é tudo —
     entre os dois, sobe o sistema e o índice espera por gente.
"""
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase

from passengers.cpf_unico import (CpfsQueSoUmaPessoaResolve, Ficha, limpar,
                                  repetidos_que_sobraram)
import importlib

from passengers.models import Passenger

# O módulo da migração tem nome que começa com número: só por importlib.
limpeza = importlib.import_module('passengers.migrations.0037_cpf_unico')
indice = importlib.import_module('passengers.migrations.0038_indice_unico_de_cpf')


class MigracaoNaoDerrubaTest(TestCase):
    def test_impasse_nao_estoura_a_migracao(self):
        """É ESTE o caso que derrubou o servidor."""
        impasse = {'069.309.480-04': [Ficha(1, False, True), Ficha(2, False, True)]}
        with patch('passengers.cpf_unico.grupos_repetidos', return_value=impasse):
            apagar, arquivar, impasses = limpar(Passenger, escrever=lambda *a: None,
                                                parar_no_impasse=False)
        self.assertEqual(impasses, [('069.309.480-04', [1, 2])])
        self.assertEqual((apagar, arquivar), ([], []))

    def test_com_gente_olhando_o_impasse_ESTOURA(self):
        """No comando, parar é o certo: ninguém fica fora do ar por isso."""
        impasse = {'069.309.480-04': [Ficha(1, False, True), Ficha(2, False, True)]}
        with patch('passengers.cpf_unico.grupos_repetidos', return_value=impasse):
            with self.assertRaises(CpfsQueSoUmaPessoaResolve):
                limpar(Passenger, escrever=lambda *a: None)

    def test_a_migracao_engole_ate_o_erro_inesperado(self):
        """Qualquer tropeço da limpeza vira recado — a subida vem antes."""
        # `patch` por string não aceita módulo que começa com número.
        with patch.object(limpeza, 'limpar', side_effect=RuntimeError('boom')):
            limpeza.arrumar(_apps(), None)     # não estoura

    def test_o_indice_espera_quando_ainda_ha_repetido(self):
        with patch.object(indice, 'repetidos_que_sobraram',
                          return_value=[('069.309.480-04', [1, 2])]), \
             patch.object(indice, '_ja_tem_o_indice', return_value=False):
            editor = _EditorDeMentira()
            indice.por_o_indice(_apps(), editor)
        self.assertEqual(editor.criou, [], 'o índice não pode nascer sobre dado repetido')

    def test_banco_limpo_ganha_o_indice(self):
        with patch.object(indice, 'repetidos_que_sobraram', return_value=[]), \
             patch.object(indice, '_ja_tem_o_indice', return_value=False):
            editor = _EditorDeMentira()
            indice.por_o_indice(_apps(), editor)
        self.assertEqual(len(editor.criou), 1)

    def test_rodar_de_novo_nao_tenta_criar_duas_vezes(self):
        with patch.object(indice, '_ja_tem_o_indice', return_value=True):
            editor = _EditorDeMentira()
            indice.por_o_indice(_apps(), editor)
        self.assertEqual(editor.criou, [])


class QuemSobrouTest(TestCase):
    def test_o_banco_de_teste_ja_esta_limpo(self):
        """A pergunta que a migração faz antes de criar o índice — e que evita
        descobrir a repetição pelo IntegrityError no meio do deploy."""
        self.assertEqual(repetidos_que_sobraram(Passenger), [])

    def test_rascunho_e_lixeira_nao_contam(self):
        Passenger.objects.create(full_name='UM', cpf='111.444.777-35', status='rascunho')
        Passenger.objects.create(full_name='OUTRO', cpf='111.444.777-35', status='rascunho')
        p = Passenger.objects.create(full_name='TERCEIRO', cpf='111.444.777-35')
        p.is_deleted = True
        p.save()
        self.assertEqual(repetidos_que_sobraram(Passenger), [])


class ComandoTest(TestCase):
    def test_sem_aplicar_nao_mexe_em_nada(self):
        with patch('passengers.management.commands.travar_cpf_unico.indice_existe',
                   return_value=False):
            call_command('travar_cpf_unico')

    def test_indice_ja_existente_e_caso_encerrado(self):
        call_command('travar_cpf_unico')      # o banco de teste já tem o índice

    def test_com_impasse_o_comando_para_e_diz_quais(self):
        impasse = {'069.309.480-04': [Ficha(1, False, True), Ficha(2, False, True)]}
        with patch('passengers.management.commands.travar_cpf_unico.indice_existe',
                   return_value=False), \
             patch('passengers.cpf_unico.grupos_repetidos', return_value=impasse):
            with self.assertRaises(CommandError) as erro:
                call_command('travar_cpf_unico', '--aplicar')
        self.assertIn('069.309.480-04', str(erro.exception))


def _apps():
    from django.apps import apps
    return apps


class _EditorDeMentira:
    """Anota o que criaria, sem tocar no banco de teste (que já tem o índice)."""
    connection = connection

    def __init__(self):
        self.criou = []

    def add_constraint(self, model, constraint):
        self.criou.append(constraint.name)


class DuasMigracoesTest(TestCase):
    """A separação é o conserto, não arrumação: juntar as duas de novo derruba
    o servidor no próximo deploy."""

    def test_a_limpeza_nao_mexe_em_esquema(self):
        tipos = [type(op).__name__ for op in limpeza.Migration.operations]
        self.assertEqual(tipos, ['RunPython'],
                         'apagar linha e criar índice na mesma transação: o Postgres recusa')

    def test_o_indice_vem_depois_e_sozinho(self):
        self.assertIn(('passengers', '0037_cpf_unico'), indice.Migration.dependencies)
        self.assertFalse(indice.Migration.atomic,
                         'sem atomic=False, o erro do índice aborta a transação em que o '
                         'Django grava que a migração passou')

    def test_o_estado_continua_conhecendo_a_constraint(self):
        """O model tem a constraint no Meta; se o estado não a tivesse, todo
        `makemigrations` seguinte tentaria criá-la de novo."""
        op = indice.Migration.operations[0]
        self.assertEqual([type(o).__name__ for o in op.state_operations], ['AddConstraint'])
        self.assertEqual(op.state_operations[0].constraint.name, 'uniq_cpf_de_passageiro_ativo')

    def test_erro_do_banco_na_criacao_vira_recado(self):
        class EditorQueFalha:
            connection = connection
            def add_constraint(self, *a):
                raise Exception('cannot CREATE INDEX ... pending trigger events')
        with patch.object(indice, 'repetidos_que_sobraram', return_value=[]), \
             patch.object(indice, '_ja_tem_o_indice', return_value=False):
            indice.por_o_indice(_apps(), EditorQueFalha())     # não estoura
