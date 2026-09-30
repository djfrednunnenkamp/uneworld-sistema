"""O COMBO FICA GUARDADO — e não é da pessoa, é da empresa.

Dois pedidos do Fred, no mesmo dia (28/09/2026):

  1. *"não quero que o combo gere um arquivo aqui nos meus documentos; não são
     meus documentos e não precisa ficar ocupando a minha memória — esses
     documentos são da empresa"*;

  2. *"toda vez que eu clico ali no botão ele tá regenerando os combos, mas eu
     geralmente só vou fazer isso uma vez. Se eu quiser refazer, daí eu clico
     pra refazer. Ou se eu mudar alguma pessoa, se passa dinheiro no voucher,
     daí sim ele altera"*.

O que se garante aqui: a pasta nasce no espaço DA EMPRESA e não consome a cota
pessoal de ninguém; o GET conta o que já existe para o pop-up mostrar em vez de
montar; refazer troca os arquivos e MANTÉM o endereço; e quem está logado não
bate na porta do próprio material.

Quem percebe que a viagem mudou é o navegador (é lá que os PDFs são montados —
ver `utils/comboPreViagem.js`); aqui só se guarda e se devolve o resumo dele.
"""
import json
from datetime import date

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from drive.models import DriveNode, DrivePublicLink
from drive.usage import storage_usage, would_exceed
from passengers.models import Passenger
from trips.models import PassengerList, ListEnrollment
from users_api.models import UserPermissions
from vouchers.combo import NOME_DA_PASTA_MAE
from vouchers.models import ComboPreViagem

PDF = b'%PDF-1.4\n%%EOF\n'
NOMES = ('Para imprimir — Alpes.pdf', 'Passaportes Gp Alpes.pdf')


def pdf(nome):
    return SimpleUploadedFile(nome, PDF, content_type='application/pdf')


class BaseDoCombo(TestCase):
    """A montagem comum: um operador com `voucher_combo`, uma lista e o guia
    dela (é o guia que abre o link — ver `drive/tests_porta_do_guia.py`)."""

    def setUp(self):
        self.u = self._operador('op')
        self.client = APIClient()
        self.client.force_authenticate(self.u)
        self.pl = PassengerList.objects.create(name='Alpes')
        self.guia = Passenger.objects.create(full_name='Marina Alves', is_guide=True,
                                             cpf='529.982.247-25', birth_date=date(1985, 3, 14))
        ListEnrollment.objects.create(passenger_list=self.pl, passenger=self.guia)

    def _operador(self, login):
        u = User.objects.create_user(login, f'{login}@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.voucher_view = True
        p.voucher_combo = True
        p.save()
        return u

    def _gerar(self, impressao='abc123', pecas=None, cli=None):
        dados = {'file': [pdf(n) for n in NOMES]}
        if impressao:
            dados['impressao'] = impressao
        if pecas is not None:
            dados['pecas'] = json.dumps(pecas)
        return (cli or self.client).post(f'/api/vouchers/{self.pl.id}/combo/', dados, format='multipart')

    def _estado(self, cli=None):
        return (cli or self.client).get(f'/api/vouchers/{self.pl.id}/combo/')


class ComboGuardadoTest(BaseDoCombo):
    # ── 1. NÃO É "MEU DOCUMENTO" ────────────────────────────────────────────
    def test_as_pastas_dos_combos_ficam_TODAS_dentro_de_uma_so(self):
        """Pedido do Fred (29/09/2026): *"ele vai gerar uma pasta pra cada
        voucher; faz uma pasta e bota todas as subpastas dentro dela"*. Cada
        viagem vira uma pasta, e num ano são dezenas soltas na raiz dos
        Documentos da empresa, misturadas com o que não tem nada a ver."""
        from vouchers.combo import NOME_DA_PASTA_MAE
        pasta = DriveNode.objects.get(pk=self._gerar().json()['folder_id'])
        self.assertIsNotNone(pasta.parent, 'a pasta do combo não pode ficar solta na raiz')
        self.assertEqual(pasta.parent.name, NOME_DA_PASTA_MAE)
        self.assertEqual(pasta.parent.scope, 'empresa')
        self.assertIsNone(pasta.parent.parent, 'a mãe é que fica na raiz')

    def test_a_segunda_viagem_entra_na_MESMA_pasta_mae(self):
        outra = PassengerList.objects.create(name='Chile')
        ListEnrollment.objects.create(passenger_list=outra, passenger=self.guia)
        primeira = DriveNode.objects.get(pk=self._gerar().json()['folder_id'])
        r = self.client.post(f'/api/vouchers/{outra.id}/combo/',
                             {'file': [pdf(n) for n in NOMES]}, format='multipart')
        segunda = DriveNode.objects.get(pk=r.json()['folder_id'])
        self.assertEqual(primeira.parent_id, segunda.parent_id)
        self.assertEqual(DriveNode.objects.filter(name=NOME_DA_PASTA_MAE).count(), 1)

    def test_a_mae_RENOMEADA_continua_sendo_a_mesma(self):
        """Procurar só pelo nome criaria uma segunda pasta no dia em que alguém
        renomeasse "Combos pré-viagem" para "Combos"."""
        mae = DriveNode.objects.get(pk=self._gerar().json()['folder_id']).parent
        mae.name = 'Combos'
        mae.save(update_fields=['name'])
        outra = PassengerList.objects.create(name='Chile')
        ListEnrollment.objects.create(passenger_list=outra, passenger=self.guia)
        r = self.client.post(f'/api/vouchers/{outra.id}/combo/',
                             {'file': [pdf(n) for n in NOMES]}, format='multipart')
        self.assertEqual(DriveNode.objects.get(pk=r.json()['folder_id']).parent_id, mae.id)

    def test_combo_ANTIGO_solto_na_raiz_e_recolhido(self):
        """Mover não mexe no link: ele aponta para a pasta, não para o caminho.
        Quem já recebeu o combo continua abrindo o mesmo endereço."""
        velha = DriveNode.objects.create(owner=self.u, kind='folder', scope='empresa',
                                         name='Combo pré-viagem — Alpes')
        d = self._gerar().json()
        self.assertEqual(d['folder_id'], velha.id, 'é a MESMA pasta')
        velha.refresh_from_db()
        self.assertIsNotNone(velha.parent, 'foi recolhida para dentro da mãe')

    def test_a_pasta_nasce_no_espaco_da_empresa(self):
        pasta = DriveNode.objects.get(pk=self._gerar().json()['folder_id'])
        self.assertEqual(pasta.scope, 'empresa')
        self.assertEqual(pasta.owner, self.u, 'continua tendo dono: é ele que responde pelo link')
        for arquivo in pasta.children.all():
            self.assertEqual(arquivo.scope, 'empresa',
                             'os arquivos também — senão a listagem da empresa mostra a pasta vazia')

    def test_o_combo_nao_aparece_em_meus_arquivos(self):
        # Mesmo para quem ENXERGA o próprio Drive: a pasta não está lá.
        perm = UserPermissions.objects.get(user=self.u)
        perm.documentos_view = True
        perm.save()
        self.u = User.objects.get(pk=self.u.pk)     # a memória de permissões é por instância
        self.client.force_authenticate(self.u)
        self._gerar()
        raiz = self.client.get('/api/drive/')
        self.assertEqual(raiz.status_code, 200, raiz.content)
        nomes = [i['name'] for i in raiz.json().get('items', [])]
        self.assertNotIn('Combo pré-viagem — Alpes', nomes)

    def test_o_combo_nao_ocupa_a_memoria_de_ninguem(self):
        antes = storage_usage(self.u)['used_bytes']
        self._gerar()
        self.assertEqual(storage_usage(self.u)['used_bytes'], antes,
                         'material da empresa não encolhe a cota pessoal de quem o montou')

    def test_a_cota_pessoal_continua_contando_o_que_e_pessoal(self):
        """A regra é sobre o ESPAÇO, não sobre o Drive inteiro — senão bastaria
        mandar tudo para a empresa para não ter teto nenhum."""
        perm = UserPermissions.objects.get(user=self.u)
        perm.storage_limit_bytes = 1000
        perm.save()
        DriveNode.objects.create(owner=self.u, kind='file', name='meu.pdf', file_size=900)
        dono = User.objects.get(pk=self.u.pk)       # a memória de permissões é por instância
        self.assertEqual(storage_usage(dono)['used_bytes'], 900)
        self.assertTrue(would_exceed(dono, 200), 'o arquivo pessoal conta, como sempre contou')

    def test_o_combo_da_empresa_nao_empurra_ninguem_para_fora_do_teto(self):
        perm = UserPermissions.objects.get(user=self.u)
        perm.storage_limit_bytes = 1000
        perm.save()
        self._gerar()
        dono = User.objects.get(pk=self.u.pk)
        self.assertEqual(storage_usage(dono)['used_bytes'], 0)
        self.assertFalse(would_exceed(dono, 900))

    def test_combo_antigo_muda_de_lugar_sozinho(self):
        """O combo do Fred já estava em "Meus Documentos" quando ele reclamou.
        No primeiro uso ele muda de espaço — e não vira uma SEGUNDA pasta com o
        mesmo nome, que é o jeito de perder o link que já foi mandado."""
        velha = DriveNode.objects.create(owner=self.u, kind='folder',
                                         name='Combo pré-viagem — Alpes', scope='pessoal')
        DriveNode.objects.create(owner=self.u, parent=velha, kind='file',
                                 name='antigo.pdf', scope='pessoal')
        d = self._gerar().json()
        self.assertEqual(d['folder_id'], velha.id, 'é a MESMA pasta')
        velha.refresh_from_db()
        self.assertEqual(velha.scope, 'empresa')
        self.assertEqual(DriveNode.objects.filter(name='Combo pré-viagem — Alpes').count(), 1)

    # ── 2. CLICAR NO BOTÃO NÃO REFAZ O COMBO ────────────────────────────────
    def test_sem_combo_montado_o_estado_diz_que_nao_ha(self):
        d = self._estado().json()
        self.assertFalse(d['existe'])
        self.assertIsNone(d['url'])
        self.assertEqual(d['itens'], [])
        self.assertEqual(ComboPreViagem.objects.count(), 0)

    def test_depois_de_montar_o_estado_conta_tudo_sem_montar_nada(self):
        gerado = self._gerar(impressao='r1', pecas={'hoteis': True, 'roteiro': False}).json()
        d = self._estado().json()
        self.assertTrue(d['existe'])
        self.assertEqual(d['url'], gerado['url'])
        self.assertEqual([i['name'] for i in d['itens']], sorted(NOMES))
        self.assertEqual(d['impressao'], 'r1', 'o resumo volta para o navegador comparar')
        self.assertEqual(d['pecas'], {'hoteis': True, 'roteiro': False})
        self.assertTrue(d['gerado_em'])
        self.assertEqual(d['quem_abre'][0]['nome'], 'MARINA ALVES')

    def test_o_POST_responde_o_MESMO_que_o_GET(self):
        """Uma tela só, um formato só: o pop-up que acabou de gerar e o que
        apenas abriu leem a mesma resposta."""
        gerado = self._gerar(impressao='r1').json()
        self.assertEqual(set(gerado), set(self._estado().json()))
        self.assertTrue(gerado['existe'])

    def test_refazer_troca_os_arquivos_e_MANTEM_o_endereco(self):
        antes = self._gerar(impressao='r1').json()
        depois = self._gerar(impressao='r2')
        self.assertEqual(depois.json()['url'], antes['url'],
                         'trocar o token mataria o link que já foi mandado ao guia')
        self.assertEqual(len(depois.json()['itens']), 2, 'os velhos foram para a lixeira')
        self.assertEqual(self._estado().json()['impressao'], 'r2')
        self.assertEqual(ComboPreViagem.objects.count(), 1, 'uma memória por viagem')

    def test_o_endereco_desligado_faz_o_combo_voltar_a_ser_oferecido(self):
        """Sem endereço que abra não há o que mandar para o guia — e mostrar os
        arquivos com um link morto seria pior do que oferecer refazer."""
        self._gerar()
        DrivePublicLink.objects.update(revoked_at='2026-09-28T12:00:00Z')
        self.assertFalse(self._estado().json()['existe'])

    def test_a_pasta_excluida_faz_o_combo_voltar_a_ser_oferecido(self):
        d = self._gerar().json()
        DriveNode.objects.filter(pk=d['folder_id']).update(is_deleted=True)
        self.assertFalse(self._estado().json()['existe'])

    # ── 3. QUEM ESTÁ LOGADO NÃO BATE NA PRÓPRIA PORTA ───────────────────────
    def test_quem_montou_baixa_o_zip_sem_se_identificar(self):
        """A porta existe para quem recebeu o endereço por fora. Pedir o CPF do
        guia a quem acabou de montar o combo é pedir o documento de OUTRA
        pessoa — ninguém consegue.

        COM LOGIN DE VERDADE, de propósito. A primeira versão deste teste usava
        `force_authenticate`, que empurra o usuário para dentro da view sem
        passar pela autenticação — e por isso dava verde sobre um caminho que
        NÃO EXISTIA: as rotas públicas declaravam `authentication_classes([])`,
        o DRF nem olhava o cookie, e no navegador `request.user` era sempre
        anônimo. O "Baixar tudo" chegou quebrado ao Fred com este teste verde
        (28/09/2026). Teste de porta se faz batendo na porta.
        """
        token = self._gerar().json()['url'].rsplit('/', 1)[-1]
        logado = APIClient()
        self.assertTrue(logado.login(username='op', password='pw12345678'))
        self.assertEqual(logado.get(f'/api/drive/p/{token}/zip/').status_code, 200)
        self.assertEqual(logado.get(f'/api/drive/p/{token}/info/').status_code, 200)

    def test_o_zip_sai_pela_porta_do_VOUCHER(self):
        """É por aqui que o botão "Baixar tudo (.zip)" passa.

        Não pelo link público (que tem a porta do guia) nem pela porta do Drive
        (que pede permissão de Documentos — quem trabalha com vouchers pode não
        ter nenhuma). O porteiro do combo é o voucher, do começo ao fim.
        """
        self._gerar()
        r = self.client.get(f'/api/vouchers/{self.pl.id}/combo/zip/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/zip')
        corpo = b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content
        self.assertTrue(corpo.startswith(b'PK'), 'é um zip de verdade')
        self.assertIn('attachment', r['Content-Disposition'])

    def test_quem_trabalha_com_vouchers_e_NAO_usa_o_drive_baixa_igual(self):
        """O caso que derrubaria a primeira correção: o zip pela porta do Drive
        respondia 403 para quem só tem `voucher_combo`."""
        self._gerar()
        perm = UserPermissions.objects.get(user=self.u)
        for campo in [f.name for f in UserPermissions._meta.get_fields()
                      if f.name.startswith('documentos_')]:
            setattr(perm, campo, False)
        perm.save()
        cli = APIClient()
        cli.force_authenticate(User.objects.get(pk=self.u.pk))
        self.assertEqual(cli.get(f'/api/vouchers/{self.pl.id}/combo/zip/').status_code, 200)

    def test_sem_combo_montado_nao_ha_zip(self):
        r = self.client.get(f'/api/vouchers/{self.pl.id}/combo/zip/')
        self.assertEqual(r.status_code, 404)

    def test_quem_nao_pode_ver_continua_batendo_na_porta(self):
        """A exceção é "já podia abrir isso", não "está logado"."""
        token = self._gerar().json()['url'].rsplit('/', 1)[-1]
        outro = APIClient()
        outro.force_authenticate(User.objects.create_user('zé', 'z@x.com', 'pw12345678'))
        self.assertEqual(outro.get(f'/api/drive/p/{token}/info/').status_code, 401)

    # ── 4. O COMBO É DA VIAGEM, NÃO DE QUEM CLICOU ──────────────────────────
    def test_outro_operador_encontra_o_combo_para_mandar(self):
        self._gerar()
        colega = APIClient()
        colega.force_authenticate(self._operador('colega'))
        d = self._estado(cli=colega).json()
        self.assertTrue(d['existe'], 'quem monta hoje pode não ser quem manda amanhã')
        r = colega.post(f'/api/vouchers/{self.pl.id}/combo/enviar/',
                        {'emails': 'guia@exemplo.com'}, format='json')
        self.assertNotEqual(r.status_code, 400, r.content)


class SenhaDoComboTest(BaseDoCombo):
    """A SENHA DO LINK PODE SER LIDA DE VOLTA.

    Pedido do Fred (28/09/2026): *"se eu já gerei a senha do link, essa senha
    tem que aparecer aqui também, para não precisar ficar regenerando esse link
    toda hora que eu esqueci a senha"*.

    É uma exceção estreita à regra da casa (senha vira hash e não volta), e ela
    se sustenta porque a senha do link não é credencial de ninguém: é uma
    palavra combinada entre a operadora e o guia, gerada pelo sistema. Quem a
    definiu precisa repeti-la ao telefone três dias depois. Ver `core/segredo.py`.
    """

    def _gerar_com_senha(self, senha='Pk7-QwZ2'):
        return self.client.post(f'/api/vouchers/{self.pl.id}/combo/',
                                {'file': [pdf(n) for n in NOMES], 'proteger': '1', 'senha': senha},
                                format='multipart')

    def test_a_senha_volta_para_quem_pode_mandar_o_link(self):
        self._gerar_com_senha()
        d = self._estado().json()
        self.assertTrue(d['protegido'])
        self.assertEqual(d['senha'], 'Pk7-QwZ2')

    def test_sem_senha_nao_ha_senha_para_mostrar(self):
        self._gerar()
        d = self._estado().json()
        self.assertFalse(d['protegido'])
        self.assertEqual(d['senha'], '')

    def test_a_PORTA_continua_conferindo_pelo_HASH(self):
        """A cópia legível é para mostrar; quem valida é o hash de sempre."""
        link = DrivePublicLink.objects.get(node_id=self._gerar_com_senha().json()['folder_id'])
        self.assertTrue(link.senha_hash.startswith('pbkdf2_'), link.senha_hash[:12])
        self.assertTrue(link.confere_senha('Pk7-QwZ2'))
        self.assertFalse(link.confere_senha('outra'))

    def test_a_copia_guardada_nao_e_a_senha_em_claro(self):
        """Um dump do banco, sozinho, não entrega a senha."""
        link = DrivePublicLink.objects.get(node_id=self._gerar_com_senha().json()['folder_id'])
        self.assertNotIn('Pk7-QwZ2', link.senha_guardada)
        self.assertTrue(link.senha_guardada.startswith('gAAAA'), 'cifrada com Fernet')

    def test_tirar_a_protecao_apaga_as_duas_copias(self):
        self._gerar_com_senha()
        self.client.post(f'/api/vouchers/{self.pl.id}/combo/',
                         {'file': [pdf(n) for n in NOMES], 'proteger': '0'}, format='multipart')
        link = DrivePublicLink.objects.get(node__name='Combo pré-viagem — Alpes')
        self.assertEqual(link.senha_hash, '')
        self.assertEqual(link.senha_guardada, '')
        self.assertEqual(self._estado().json()['senha'], '')

    def test_refazer_sem_mexer_na_senha_nao_perde_a_senha(self):
        """O caso normal: alguém entrou na lista e o combo é refeito. A senha
        que já foi dada ao guia não pode mudar por causa disso."""
        self._gerar_com_senha()
        self._gerar()                      # refaz sem falar de senha
        d = self._estado().json()
        self.assertTrue(d['protegido'])
        self.assertEqual(d['senha'], 'Pk7-QwZ2')

    def test_senha_velha_que_nao_abre_mais_nao_vira_senha_vazia(self):
        """Link de antes desta cópia existir: há senha, mas não dá para lê-la.
        A tela precisa saber a diferença entre "não tem" e "não sei qual é"."""
        self._gerar_com_senha()
        DrivePublicLink.objects.update(senha_guardada='')      # como ficariam os antigos
        d = self._estado().json()
        self.assertTrue(d['protegido'], 'continua protegido')
        self.assertEqual(d['senha'], '')
