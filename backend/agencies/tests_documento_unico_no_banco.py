"""UM CNPJ, UMA AGÊNCIA — a trava que vale até para quem escreve POR FORA.

Pedido do Fred (03/10/2026): *"bote mesmo a questão de trava que tem do CPF no
passageiro, porque só pode ter um CNPJ na lista de agências, nunca pode ter
dois iguais — eu preciso que tu faça esse bloqueio no banco de dados"*.

O serializer já recusava (`tests_quem_salva_primeiro_ganha`), mas serializer é
porta: a importação de planilha fala direto com o model e passava por baixo
dela. Estes testes cobram o BANCO — `Agency.objects.create(...)` sem passar por
tela nenhuma — e cobram as duas condições que fazem a trava ser usável:
rascunho e lixeira ficam de fora, e o documento tem uma forma só.
"""
import importlib

from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase

from agencies.documento_unico import (INDICES, canonico, canonizar,
                                      repetidos_que_sobraram)
from agencies.models import Agency

# Os módulos das migrações têm nome começando com número: só por importlib.
M25 = importlib.import_module('agencies.migrations.0025_documento_de_agencia_numa_forma_so')
M26 = importlib.import_module('agencies.migrations.0026_indice_unico_de_documento')

CNPJ = '12.345.678/0001-95'
SO_DIGITOS = '12345678000195'
CPF = '069.309.480-04'


class TravaNoBancoTest(TestCase):
    def test_duas_agencias_vivas_com_o_mesmo_CNPJ_nao_cabem(self):
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Agency.objects.create(company_name='VIAGENS 2', cnpj=CNPJ)

    def test_a_GRAFIA_diferente_nao_é_outra_agência(self):
        """O buraco que a canonização fecha: a tela grava pontuado e a
        importação grava só dígitos. Sem uma forma só, o índice via duas
        empresas onde sempre houve uma."""
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                # Como a IMPORTAÇÃO escreve: só dígitos.
                Agency.objects.create(company_name='VIAGENS 2', cnpj=SO_DIGITOS)

    def test_a_agencia_PESSOA_FISICA_tem_a_mesma_trava_no_CPF(self):
        Agency.objects.create(person_type='fisica', company_name='ANA', cpf=CPF)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Agency.objects.create(person_type='fisica', company_name='ANA 2', cpf=CPF)

    def test_RASCUNHO_nao_reserva_documento(self):
        """Quem salva primeiro fica com a ficha — e rascunho não é salvar."""
        Agency.objects.create(name='VIAGENS', cnpj=CNPJ, status='rascunho')
        Agency.objects.create(name='VIAGENS2', cnpj=CNPJ, status='rascunho')
        Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ)   # a de verdade entra

    def test_a_LIXEIRA_nao_reserva_documento(self):
        """Excluir é reversível: a ficha na lixeira pode carregar o documento
        de quem ficou sem travar ninguém."""
        Agency.objects.create(company_name='ANTIGA', cnpj=CNPJ, is_deleted=True)
        Agency.objects.create(company_name='NOVA', cnpj=CNPJ)

    def test_documento_VAZIO_nao_colide_com_documento_vazio(self):
        """A agência sem documento ainda não é repetição de ninguém."""
        Agency.objects.create(company_name='UMA', cnpj='')
        Agency.objects.create(company_name='OUTRA', cnpj='')

    def test_trocar_para_pessoa_fisica_libera_o_CNPJ(self):
        """`save()` limpa a coluna do outro tipo: o documento antigo não pode
        ficar órfão segurando um número que ninguém mais usa."""
        a = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ)
        a.person_type = 'fisica'
        a.cpf = CPF
        a.save()
        a.refresh_from_db()
        self.assertEqual(a.cnpj, '')
        Agency.objects.create(company_name='OUTRA', cnpj=CNPJ)   # o número ficou livre

    def test_a_propria_agencia_continua_salvando(self):
        a = Agency.objects.create(company_name='VIAGENS LTDA', cnpj=CNPJ)
        a.city = 'Blumenau'
        a.save()


class FormaUnicaTest(TestCase):
    def test_o_save_canoniza_as_duas_colunas(self):
        a = Agency.objects.create(company_name='X', cnpj=SO_DIGITOS)
        a.refresh_from_db()
        self.assertEqual(a.cnpj, CNPJ)
        b = Agency.objects.create(person_type='fisica', company_name='Y', cpf='06930948004')
        b.refresh_from_db()
        self.assertEqual(b.cpf, CPF)

    def test_o_que_nao_tem_11_nem_14_digitos_fica_como_esta(self):
        """Documento estrangeiro, cadastro pela metade ou lixo antigo: inventar
        um formato para isso seria estragar o dado em vez de arrumá-lo."""
        self.assertEqual(canonico('  AB-998  '), 'AB-998')
        self.assertEqual(canonico(''), '')
        self.assertEqual(canonico(None), '')

    def test_canonizar_arruma_o_que_ja_estava_no_banco(self):
        """O que a migração 0025 faz. Escreve por baixo do `save()` (como a
        importação antiga fazia) para ter as duas grafias no banco."""
        a = Agency.objects.create(company_name='X', cnpj=CNPJ)
        Agency.objects.filter(pk=a.pk).update(cnpj=SO_DIGITOS)
        self.assertEqual(canonizar(Agency), 1)
        a.refresh_from_db()
        self.assertEqual(a.cnpj, CNPJ)


class SemATravaMixin:
    """Volta o banco ao estado de ANTES da migração — e o devolve depois.

    Com os índices no lugar não dá nem para criar a sujeira que a migração
    existe para resolver: o próprio banco recusa. Estes testes tiram as duas
    constraints, sujam, rodam a migração e conferem.

    `TransactionTestCase`, e não `TestCase`, porque mexer em esquema é o que
    está sendo testado: o SQLite recusa o `schema_editor` dentro da transação
    em que o `TestCase` embrulha cada teste. Sem o embrulho, a limpeza é por
    nossa conta — daí o `tearDown` devolver a trava, senão o teste seguinte
    rodaria num banco sem ela e passaria achando que testou alguma coisa.
    """

    def setUp(self):
        self.tirar_a_trava()

    def tearDown(self):
        from django.db import connection
        Agency.objects.all().delete()
        por_nome = {c.name: c for c in Agency._meta.constraints}
        faltando = set(INDICES.values()) - self.indices_no_banco()
        if faltando:
            with connection.schema_editor() as editor:
                for nome in faltando:
                    editor.add_constraint(Agency, por_nome[nome])

    def tirar_a_trava(self):
        from django.db import connection
        por_nome = {c.name: c for c in Agency._meta.constraints}
        presentes = self.indices_no_banco()
        with connection.schema_editor() as editor:
            for nome in INDICES.values():
                if nome in presentes:
                    editor.remove_constraint(Agency, por_nome[nome])

    def indices_no_banco(self):
        from django.db import connection
        with connection.cursor() as cursor:
            existentes = connection.introspection.get_constraints(
                cursor, Agency._meta.db_table)
        return {nome for nome in INDICES.values() if nome in existentes}


class AntesDeCriarOIndiceTest(SemATravaMixin, TransactionTestCase):
    """`repetidos_que_sobraram` é a pergunta que a migração faz ao banco antes
    de criar o índice — perguntar é mais barato do que descobrir pelo
    `IntegrityError` no meio de um deploy."""

    def test_conta_pela_mesma_regra_do_indice(self):
        a = Agency.objects.create(company_name='A', cnpj=CNPJ)
        b = Agency.objects.create(company_name='B', cnpj=CNPJ)
        sobraram = repetidos_que_sobraram(Agency)
        self.assertEqual(len(sobraram), 1)
        campo, doc, ids = sobraram[0]
        self.assertEqual(campo, 'cnpj')
        self.assertEqual(doc, CNPJ)
        self.assertEqual(sorted(ids), sorted([a.pk, b.pk]))

    def test_rascunho_e_lixeira_nao_contam(self):
        Agency.objects.create(company_name='A', cnpj=CNPJ)
        Agency.objects.create(name='B', cnpj=CNPJ, status='rascunho')
        Agency.objects.create(company_name='C', cnpj=CNPJ, is_deleted=True)
        self.assertEqual(repetidos_que_sobraram(Agency), [])


class ODeployTest(SemATravaMixin, TransactionTestCase):
    """O QUE VAI ACONTECER NO SERVIDOR — as duas migrações, sobre dado sujo.

    Pergunta do Fred (03/10/2026): *"checar se a migração vai rodar tudo
    certinho no banco de dados, de deploy"*. Aqui elas rodam de verdade (as
    próprias funções de `0025` e `0026`) sobre o banco que o servidor tem: as
    duas grafias do mesmo documento, repetição entre vivas, rascunho e lixeira
    carregando o mesmo número.

    O que NÃO pode acontecer, em nenhum caminho: a migração estourar. O
    `entrypoint.sh` roda o `migrate` com `set -e` e leva o container junto
    (25/09/2026 — levou).
    """

    def _rodar_as_migracoes(self):
        """Chama as funções das duas migrações como o `migrate` as chama."""
        import importlib
        from django.apps import apps as registro
        from django.db import connection
        m25 = importlib.import_module('agencies.migrations.0025_documento_de_agencia_numa_forma_so')
        m26 = importlib.import_module('agencies.migrations.0026_indice_unico_de_documento')
        with connection.schema_editor(atomic=False) as editor:
            m25.numa_forma_so(registro, editor)
            m26.por_os_indices(registro, editor)

    def test_banco_limpo_a_trava_entra(self):
        Agency.objects.create(company_name='A', cnpj=CNPJ)
        Agency.objects.create(person_type='fisica', company_name='B', cpf=CPF)
        self._rodar_as_migracoes()
        self.assertEqual(self.indices_no_banco(), set(INDICES.values()))

    def test_as_duas_grafias_do_mesmo_documento_viram_uma_so(self):
        """Como o banco do servidor está hoje: a tela gravou pontuado e a
        importação gravou só dígitos, em agências DIFERENTES."""
        a = Agency.objects.create(company_name='DA TELA', cnpj=CNPJ)
        b = Agency.objects.create(company_name='DA PLANILHA', cnpj='11.111.111/0001-11')
        Agency.objects.filter(pk=b.pk).update(cnpj='11111111000111')   # como a importação escrevia
        self._rodar_as_migracoes()
        b.refresh_from_db()
        self.assertEqual(b.cnpj, '11.111.111/0001-11')
        self.assertEqual(a.cnpj, CNPJ)
        self.assertEqual(self.indices_no_banco(), set(INDICES.values()))

    def test_repetida_ENTRE_VIVAS_nao_derruba_o_deploy_e_adia_a_trava(self):
        a = Agency.objects.create(company_name='UMA', cnpj=CNPJ)
        b = Agency.objects.create(company_name='OUTRA', cnpj='11.111.111/0001-11')
        Agency.objects.filter(pk=b.pk).update(cnpj=SO_DIGITOS)   # mesma empresa, outra grafia

        self._rodar_as_migracoes()        # não pode estourar

        # A trava ficou para depois, e NINGUÉM foi apagado nem escondido.
        self.assertEqual(self.indices_no_banco(), {INDICES['cpf']},
                         'o CNPJ fica para depois; o CPF, que está limpo, entra na hora')
        a.refresh_from_db(); b.refresh_from_db()
        self.assertFalse(a.is_deleted)
        self.assertFalse(b.is_deleted)
        self.assertEqual(Agency.objects.count(), 2)
        # ...mas a canonização rodou: as duas agora mostram o mesmo documento,
        # que é o que faz a repetição aparecer na tela e no comando.
        self.assertEqual(b.cnpj, CNPJ)

    def test_depois_que_a_pessoa_mescla_o_comando_termina_o_servico(self):
        a = Agency.objects.create(company_name='UMA', cnpj=CNPJ)
        b = Agency.objects.create(company_name='OUTRA', cnpj='11.111.111/0001-11')
        Agency.objects.filter(pk=b.pk).update(cnpj=SO_DIGITOS)
        self._rodar_as_migracoes()
        self.assertNotIn(INDICES['cnpj'], self.indices_no_banco())

        # A pessoa resolveu pela tela (mesclou: a perdedora foi para a lixeira).
        Agency.objects.filter(pk=b.pk).update(is_deleted=True)

        from io import StringIO
        from django.core.management import call_command
        saida = StringIO()
        call_command('travar_documento_de_agencia', '--aplicar', stdout=saida)
        self.assertIn('Um CNPJ, uma agência', saida.getvalue())
        self.assertEqual(self.indices_no_banco(), set(INDICES.values()))
        self.assertEqual(Agency.objects.filter(pk=a.pk).count(), 1)

    def test_rodar_de_novo_nao_quebra_nada(self):
        """O container sobe dez vezes; a migração roda uma vez, mas o comando
        pode ser chamado à toa — e `por_os_indices` também é reexecutado quando
        alguém refaz o `migrate`."""
        Agency.objects.create(company_name='A', cnpj=CNPJ)
        self._rodar_as_migracoes()
        self._rodar_as_migracoes()
        self.assertEqual(self.indices_no_banco(), set(INDICES.values()))

        from io import StringIO
        from django.core.management import call_command
        saida = StringIO()
        call_command('travar_documento_de_agencia', '--aplicar', stdout=saida)
        self.assertIn('já está no banco', saida.getvalue())

    def test_sem_aplicar_o_comando_nao_mexe_em_nada(self):
        """Olhar é de graça, mexer se pede — como todo comando da casa."""
        b = Agency.objects.create(company_name='B', cnpj=CNPJ)
        Agency.objects.filter(pk=b.pk).update(cnpj=SO_DIGITOS)
        from io import StringIO
        from django.core.management import call_command
        saida = StringIO()
        call_command('travar_documento_de_agencia', stdout=saida)
        self.assertIn('Nada foi alterado', saida.getvalue())
        b.refresh_from_db()
        self.assertEqual(b.cnpj, SO_DIGITOS, 'não podia nem ter padronizado')
        self.assertEqual(self.indices_no_banco(), set())


class MesclarNaoEstouraNaTravaTest(TestCase):
    """Mesclar duas agências escolhendo o CNPJ da PERDEDORA.

    O vencedor grava ANTES de a perdedora ir para a lixeira, então ele colide
    com a linha dela — a menos que o motor libere o campo antes
    (`MERGE_UNIQUE_FIELDS`). E o valor de parking tem de CABER em
    `varchar(20)`: no Postgres, "mesclado-7-12.345.678/0001-95" derrubava o
    merge inteiro."""

    def setUp(self):
        self.eu = User.objects.create_user('chefe', 'c@x.com', 'pw12345678',
                                           is_staff=True, is_superuser=True)
        from users_api.models import UserPermissions
        UserPermissions.objects.get_or_create(user=self.eu)
        self.client.force_login(self.eu)

    def test_o_vencedor_pode_herdar_o_documento_do_perdedor(self):
        fica = Agency.objects.create(company_name='FICA', cnpj='11.111.111/0001-11')
        vai = Agency.objects.create(company_name='VAI', cnpj=CNPJ)
        r = self.client.post('/api/agencies/merge/', {
            'winner_id': fica.id, 'loser_ids': [vai.id],
            'fields': {'cnpj': vai.id},
        }, content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content[:400])
        fica.refresh_from_db(); vai.refresh_from_db()
        self.assertEqual(fica.cnpj, CNPJ)
        self.assertTrue(vai.is_deleted)
        self.assertLessEqual(len(vai.cnpj), 20, 'o valor de parking tem de caber na coluna')


class DuasMigracoesTest(TestCase):
    """AS DUAS LIÇÕES DO DEPLOY QUE MORREU (25/09/2026), travadas aqui.

    O SQLite não tem a regra do Postgres que matou aquele deploy — então ela
    não se testa rodando, se testa pela FORMA das migrações. Quem juntar as
    duas de novo "porque é mais limpo" quebra estes testes e lê o motivo.
    Gêmeo de `passengers/tests_deploy_nao_cai.py`.
    """

    def test_a_padronizacao_nao_mexe_em_esquema(self):
        tipos = [type(op).__name__ for op in M25.Migration.operations]
        self.assertEqual(tipos, ['RunPython'],
                         'mexer no dado e criar índice na mesma transação: o Postgres recusa '
                         '("cannot CREATE INDEX ... because it has pending trigger events")')

    def test_o_indice_vem_depois_e_sozinho(self):
        self.assertIn(('agencies', '0025_documento_de_agencia_numa_forma_so'),
                      M26.Migration.dependencies)
        self.assertFalse(M26.Migration.atomic,
                         'sem atomic=False, o erro do índice aborta a transação em que o '
                         'Django grava que a migração passou')
        self.assertFalse(M25.Migration.atomic,
                         'a padronização engole o próprio erro — e engolir dentro de uma '
                         'transação abortada do Postgres não adianta nada')

    def test_o_estado_continua_conhecendo_as_constraints(self):
        """O model as tem no `Meta`; se o estado não as tivesse, todo
        `makemigrations` seguinte tentaria criá-las de novo."""
        op = M26.Migration.operations[0]
        self.assertEqual([type(o).__name__ for o in op.state_operations],
                         ['AddConstraint', 'AddConstraint'])
        self.assertEqual({o.constraint.name for o in op.state_operations},
                         set(INDICES.values()))

    def test_erro_do_banco_na_criacao_vira_recado(self):
        from unittest.mock import patch
        from django.apps import apps as registro

        class EditorQueFalha:
            connection = globals()['connection']

            def add_constraint(self, *a):
                raise Exception('cannot CREATE INDEX ... pending trigger events')

        with patch.object(M26, 'repetidos_que_sobraram', return_value=[]), \
             patch.object(M26, '_ja_tem', return_value=False):
            M26.por_os_indices(registro, EditorQueFalha())     # não estoura

    def test_a_padronizacao_engole_ate_o_erro_inesperado(self):
        from unittest.mock import patch
        from django.apps import apps as registro
        with patch.object(M25, 'canonizar', side_effect=Exception('banco em chamas')):
            M25.numa_forma_so(registro, None)                  # não estoura
