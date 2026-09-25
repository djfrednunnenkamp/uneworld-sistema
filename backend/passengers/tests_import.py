"""Importação/exportação de passageiros por CSV — mesmo fluxo de agências."""
import time

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TransactionTestCase
from rest_framework.test import APIClient, APITestCase

from passengers.cpf_unico import canonico
from passengers.models import Passenger
from users_api.models import UserPermissions

BASE = '/api/passengers/'
CPF_OK = '52998224725'          # CPF válido (dígitos conferem)
# O banco guarda o CPF numa forma só (`Passenger.save()` canoniza): procurar
# pelos dígitos crus não acha mais nada — ver `passengers/cpf_unico.py`.
CPF_OK2 = '11144477735'


def _user(nome, **perms):
    u = User.objects.create_user(username=nome, password='x')
    p, _ = UserPermissions.objects.get_or_create(user=u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


def _csv(linhas, cabecalho='Nome completo;E-mail;CPF;Data de nascimento;Celular'):
    return ('﻿' + cabecalho + '\n' + '\n'.join(linhas) + '\n').encode('utf-8')


def _arquivo(dados, nome='p.csv'):
    return SimpleUploadedFile(nome, dados, content_type='text/csv')


def _esperar(cond, limite=10.0):
    fim = time.time() + limite
    while time.time() < fim:
        if cond():
            return True
        time.sleep(0.1)
    return False


class AnaliseTest(APITestCase):
    def setUp(self):
        self.importador = _user('imp', passengers_view_basic=True, passengers_import=True)
        self.client.force_authenticate(self.importador)

    def test_exige_permissao_de_importar(self):
        self.client.force_authenticate(_user('semperm', passengers_view_basic=True))
        r = self.client.post(f'{BASE}import/analyze/', {'file': _arquivo(_csv(['A;;;;']))},
                             format='multipart')
        self.assertEqual(r.status_code, 403)

    def test_arquivo_sem_coluna_de_nome_e_recusado(self):
        dados = '﻿E-mail;CPF\na@x.com;123\n'.encode('utf-8')
        r = self.client.post(f'{BASE}import/analyze/', {'file': _arquivo(dados)}, format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Nome completo', r.data['error'])

    def test_classifica_novo_existente_duplicado_e_erro(self):
        Passenger.objects.create(full_name='Maria Souza', cpf=CPF_OK)
        r = self.client.post(f'{BASE}import/analyze/', {'file': _arquivo(_csv([
            f'Maria Souza;maria@x.com;{CPF_OK};31/12/1980;',    # casa por CPF
            'João Novo;joao@x.com;;01/02/1990;',                 # novo
            'João Novo;joao@x.com;;01/02/1990;',                 # repetido no arquivo
            ';sem@nome.com;;;',                                  # sem nome → erro
        ]))}, format='multipart')
        self.assertEqual(r.status_code, 200)
        acoes = [x['action'] for x in r.data['rows']]
        self.assertEqual(acoes, ['update', 'new', 'duplicate', 'error'])
        self.assertEqual(r.data['rows'][0]['matched_by'], 'CPF')

    def test_data_no_formato_do_excel_e_cpf_invalido(self):
        r = self.client.post(f'{BASE}import/analyze/', {'file': _arquivo(_csv([
            'Ana Serial;;;29221;',        # serial do Excel = 01/01/1980
            'Beto CPF Ruim;;111.111.111-11;;',
        ]))}, format='multipart')
        linhas = r.data['rows']
        self.assertEqual(str(linhas[0]['normalized']['birth_date']), '1980-01-01')
        self.assertEqual(linhas[1]['normalized']['cpf'], '', 'CPF inválido não pode entrar')
        self.assertTrue(any('CPF inválido' in w for w in linhas[1]['warnings']))

    def test_linha_com_colunas_a_mais_vira_erro(self):
        """Valores deslocados gravariam lixo — melhor recusar a linha."""
        r = self.client.post(f'{BASE}import/analyze/', {'file': _arquivo(_csv([
            'Nome;a@x.com;;;;;sobra;sobra',
        ]))}, format='multipart')
        self.assertEqual(r.data['rows'][0]['action'], 'error')


class AplicacaoTest(TransactionTestCase):
    """O trabalho roda em thread (job), então precisa de commit de verdade."""

    def setUp(self):
        # `passengers_view_full` porque exportar passou a exigi-la: o CSV leva CPF,
        # RG e nascimento (ver tests_perms_cadeia.py).
        self.importador = _user('impjob', passengers_view_basic=True, passengers_import=True,
                                passengers_delete=True, passengers_export=True,
                                passengers_view_full=True)
        self.client = APIClient()
        self.client.force_authenticate(self.importador)

    def _aplicar(self, linhas, mode='upsert'):
        from dashboard.jobs import jobs_ativos
        r = self.client.post(f'{BASE}import/apply/', {'file': _arquivo(_csv(linhas)), 'mode': mode},
                             format='multipart')
        self.assertEqual(r.status_code, 202, r.content)
        job_id = r.data['job_id']
        achar = lambda: next((j for j in jobs_ativos() if j['job_id'] == job_id), None)
        _esperar(lambda: (achar() or {}).get('status') in ('done', 'error'))
        job = achar() or {}
        self.assertEqual(job.get('status'), 'done', job.get('error'))
        return job['resumo']

    def test_cria_e_atualiza(self):
        antigo = Passenger.objects.create(full_name='Maria Souza', cpf=CPF_OK, profession='')
        resumo = self._aplicar([f'Maria Souza Silva;maria@x.com;{CPF_OK};31/12/1980;',
                                f'Pedro Novo;pedro@x.com;{CPF_OK2};01/02/1990;(51) 99999-0000'])
        self.assertEqual(resumo['updated'], 1)
        self.assertEqual(resumo['created'], 1)
        antigo.refresh_from_db()
        self.assertEqual(antigo.full_name, 'MARIA SOUZA SILVA')
        self.assertEqual(antigo.email, 'maria@x.com')
        novo = Passenger.objects.get(cpf=canonico(CPF_OK2))
        self.assertEqual(novo.mobile, '(51) 99999-0000')

    def test_coluna_vazia_nao_apaga_o_que_ja_estava(self):
        """Quem exporta, mexe numa coluna e reimporta não pode perder o resto."""
        p = Passenger.objects.create(full_name='Ana', cpf=CPF_OK, profession='Médica',
                                     mobile='(51) 90000-0000')
        self._aplicar([f'Ana Maria;;{CPF_OK};;'])
        p.refresh_from_db()
        self.assertEqual(p.full_name, 'ANA MARIA')
        self.assertEqual(p.profession, 'Médica', 'a profissão não veio no arquivo — tinha que ficar')
        self.assertEqual(p.mobile, '(51) 90000-0000')

    def test_somente_adicionar_ignora_quem_ja_existe(self):
        Passenger.objects.create(full_name='Maria', cpf=CPF_OK)
        resumo = self._aplicar([f'Maria;;{CPF_OK};;', 'Zeca;;;;'], mode='create')
        self.assertEqual(resumo['created'], 1)
        self.assertEqual(resumo['skipped'], 1)

    def test_substituir_lista_manda_o_resto_para_a_lixeira(self):
        fica = Passenger.objects.create(full_name='Fica', cpf=CPF_OK)
        sai = Passenger.objects.create(full_name='Sai')
        resumo = self._aplicar([f'Fica;;{CPF_OK};;'], mode='all')
        self.assertEqual(resumo['deleted'], 1)
        fica.refresh_from_db(); sai.refresh_from_db()
        self.assertFalse(fica.is_deleted)
        self.assertTrue(sai.is_deleted)
        self.assertTrue(Passenger.objects.filter(pk=sai.pk).exists(), 'vai para a LIXEIRA')

    def test_modos_que_apagam_exigem_permissao_de_excluir(self):
        so_importa = _user('soimp', passengers_view_basic=True, passengers_import=True)
        self.client.force_authenticate(so_importa)
        for modo in ('all', 'delete'):
            r = self.client.post(f'{BASE}import/apply/',
                                 {'file': _arquivo(_csv(['A;;;;'])), 'mode': modo},
                                 format='multipart')
            self.assertEqual(r.status_code, 403, modo)

    def test_exportar_e_reimportar_nao_duplica(self):
        Passenger.objects.create(full_name='Açaí Silva', cpf=CPF_OK, email='acai@x.com',
                                 profession='Guia')
        r = self.client.get(f'{BASE}export/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith('﻿'.encode('utf-8')), 'sem BOM o Excel erra o acento')
        antes = Passenger.objects.count()
        # reimporta o próprio arquivo exportado
        from dashboard.jobs import jobs_ativos
        rr = self.client.post(f'{BASE}import/apply/',
                              {'file': _arquivo(r.content, 'export.csv'), 'mode': 'upsert'},
                              format='multipart')
        job_id = rr.data['job_id']
        _esperar(lambda: (next((j for j in jobs_ativos() if j['job_id'] == job_id), {}) or {})
                 .get('status') == 'done')
        self.assertEqual(Passenger.objects.count(), antes, 'reimportar não pode duplicar')
        p = Passenger.objects.get(cpf=canonico(CPF_OK))
        self.assertEqual(p.full_name, 'AÇAÍ SILVA')
        self.assertEqual(p.profession, 'Guia')
