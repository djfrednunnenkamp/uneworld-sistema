"""A COLUNA NORMALIZADA DE BUSCA — a regra, e o que ela promete não quebrar.

Pedido do Fred (01/10/2026): *"preciso dessa coluna no banco pra pesquisa ficar
melhor"*, com a regra de COMEÇO DE PALAVRA (a mesma das listas no navegador) e
com a exigência de *"teste ponta a ponta, se essa migração não vai quebrar ou
apagar nenhum nome ou deteriorar nenhum tipo de pesquisa"*.

O que se trava aqui:
  · a normalização é a MESMA do navegador (`Uni_Front/src/utils/busca.js`);
  · texto casa pelo começo da palavra, número casa em qualquer posição;
  · dois dígitos não são documento (a guarda que a busca antiga já tinha);
  · o índice se refaz sozinho em toda gravação, inclusive em `update_fields`;
  · quem NÃO tem a coluna continua se comportando exatamente como antes.
"""
from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from core.busca_normalizada import (
    MINIMO_DE_DIGITOS, indice_de_busca, normalizar, recalcular_busca, so_numeros,
)
from passengers.models import Passenger
from users_api.models import UserPermissions


class NormalizacaoTest(APITestCase):
    def test_tira_acento_caixa_e_pontuacao(self):
        self.assertEqual(normalizar('São Paulo'), 'sao paulo')
        self.assertEqual(normalizar('J. D. Silva'), 'j d silva')
        self.assertEqual(normalizar(None), '')

    def test_a_pontuacao_vira_espaco_e_nao_some(self):
        """É o ponto todo da coluna: sem isso, "afonso" não seria começo de
        palavra em "1.AFONSO" e a busca do servidor deixaria de achá-lo."""
        self.assertEqual(normalizar('1.AFONSO ANTONIO / DICK'), '1 afonso antonio dick')

    def test_so_numeros(self):
        self.assertEqual(so_numeros('(51) 99876-5432'), '51998765432')

    def test_o_indice_tem_as_duas_formas_e_vive_entre_espacos(self):
        i = indice_de_busca(['ANA MARIA', '069.309.480-04'])
        self.assertTrue(i.startswith(' ') and i.endswith(' '),
                        'sem o espaço das pontas, a primeira palavra nunca casaria')
        self.assertIn(' ana maria ', i)
        self.assertIn(' 069 309 480 04 ', i)
        self.assertIn(' 06930948004 ', i)

    def test_linha_vazia_nao_vira_indice_de_espaco(self):
        self.assertEqual(indice_de_busca([None, '', False]), '')


class ComoOModeloMantemOIndiceTest(APITestCase):
    def test_o_indice_nasce_na_gravacao(self):
        p = Passenger.objects.create(first_name='ANA', last_name='SILVA', cpf='06930948004')
        p.refresh_from_db()
        self.assertIn(' ana silva ', p.busca)
        self.assertIn(' 06930948004 ', p.busca)

    def test_gravar_UM_campo_so_nao_deixa_o_indice_para_tras(self):
        """A armadilha do `update_fields`: sem acrescentar 'busca' à lista, o
        nome mudava e a busca continuava achando pelo nome velho."""
        p = Passenger.objects.create(first_name='ANTIGO', last_name='NOME')
        p.first_name = 'NOVO'
        p.save(update_fields=['first_name'])
        p.refresh_from_db()
        self.assertIn(' novo ', p.busca)
        self.assertNotIn(' antigo ', p.busca)

    def test_recalcular_conserta_quem_ficou_para_tras(self):
        """A rede de segurança para quem gravou por fora do `save()`
        (`queryset.update()`, importação em massa)."""
        p = Passenger.objects.create(first_name='MARIA', last_name='LIMA')
        Passenger.objects.filter(pk=p.pk).update(busca='')
        self.assertEqual(recalcular_busca(Passenger.objects.filter(pk=p.pk)), 1)
        p.refresh_from_db()
        self.assertIn(' maria lima ', p.busca)


class ARegraNaAPITest(APITestCase):
    """Ponta a ponta: pela URL de verdade, com o filtro de verdade."""

    def setUp(self):
        u = User.objects.create_user('op', 'op@x.com', 'pw12345678', is_staff=True, is_superuser=True)
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(u)
        self.ana = Passenger.objects.create(first_name='ANA', last_name='SILVA',
                                            cpf='06930948004', phone1='(51) 99876-5432')
        self.adriana = Passenger.objects.create(first_name='ADRIANA', last_name='TERGOLINA')
        self.afonso = Passenger.objects.create(first_name='1.AFONSO ANTONIO', last_name='DICK',
                                               cpf='11122233396')

    def _buscar(self, termo):
        r = self.client.get('/api/passengers/', {'search': termo, 'page_size': 100})
        self.assertEqual(r.status_code, 200, r.content[:300])
        linhas = r.data['results'] if 'results' in r.data else r.data
        return {x['id'] for x in linhas}

    def test_texto_casa_pelo_COMECO_da_palavra(self):
        """O pedido do Fred: "ana" acha ANA, não ADRIANA."""
        achados = self._buscar('ana')
        self.assertIn(self.ana.id, achados)
        self.assertNotIn(self.adriana.id, achados)

    def test_o_prefixo_do_nome_nao_esconde_ninguem(self):
        """O caso que obrigou a coluna a existir: `1.AFONSO` é achado por
        "afonso" porque a pontuação virou espaço ANTES de comparar."""
        self.assertIn(self.afonso.id, self._buscar('afonso'))

    def test_acento_nao_e_motivo_para_nao_achar(self):
        maria = Passenger.objects.create(first_name='MARÍLIA', last_name='SÃO PAULO')
        self.assertIn(maria.id, self._buscar('marilia'))
        self.assertIn(maria.id, self._buscar('sao paulo'))
        self.assertIn(maria.id, self._buscar('SÃO PAULO'))

    def test_documento_casa_em_qualquer_posicao_e_sem_pontuacao(self):
        for termo in ('06930948004', '069.309.480-04', '069309', '948004'):
            self.assertIn(self.ana.id, self._buscar(termo), f'não achou por "{termo}"')

    def test_telefone_pelo_pedaco_do_meio(self):
        self.assertIn(self.ana.id, self._buscar('99876'))

    def test_DOIS_digitos_nao_sao_documento(self):
        """A guarda que a busca antiga já tinha: "51" casaria com o DDD de meio
        cadastro. Abaixo do mínimo vale a regra do texto — ainda acha o telefone
        que COMEÇA em 51, não o CPF que tem 51 no meio."""
        self.assertLess(len('51'), MINIMO_DE_DIGITOS)
        self.assertNotIn(self.afonso.id, self._buscar('51'))   # 111.222.333-96 não começa com 51
        self.assertIn(self.ana.id, self._buscar('51'))          # (51) 99876-5432 começa

    def test_cada_pedaco_do_termo_precisa_casar(self):
        self.assertEqual(self._buscar('ana silva'), {self.ana.id})
        self.assertEqual(self._buscar('silva ana'), {self.ana.id}, 'a ordem não importa')
        self.assertEqual(self._buscar('ana costa'), set())

    def test_quem_nao_casa_fica_de_fora(self):
        self.assertEqual(self._buscar('xilofone submarino'), set())

    def test_busca_vazia_devolve_a_lista(self):
        self.assertEqual(len(self._buscar('')), 3)


class ACunhaNaoAparecePraNinguemTest(APITestCase):
    """O índice é maquinário interno: ele não pode vazar para a API nem encher o
    histórico de quem lê o log."""

    def test_a_coluna_nao_sai_na_API(self):
        u = User.objects.create_user('op2', 'op2@x.com', 'pw12345678', is_staff=True, is_superuser=True)
        UserPermissions.objects.get_or_create(user=u)
        self.client.force_authenticate(u)
        Passenger.objects.create(first_name='ANA', last_name='SILVA')
        r = self.client.get('/api/passengers/', {'page_size': 1})
        linhas = r.data['results'] if 'results' in r.data else r.data
        self.assertNotIn('busca', linhas[0])

    def test_a_coluna_nao_entra_no_log_de_auditoria(self):
        """Ela muda em TODA gravação. No log, apareceria ao lado da mudança de
        verdade dizendo a mesma coisa em minúsculas — ruído puro."""
        from audit.tracking import SKIP_FIELDS
        self.assertIn('busca', SKIP_FIELDS)
