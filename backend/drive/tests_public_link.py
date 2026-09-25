"""Link público de um arquivo do Drive: abre sem login, para quem tiver o endereço.

É a funcionalidade mais perigosa do Drive — expõe um arquivo para fora do
sistema —, então o que está travado aqui é sobretudo o que ela NÃO pode fazer:
não pode nascer sem permissão, não pode sobreviver ao desligamento, não pode
sobreviver à lixeira, e não pode servir HTML inline na origem da API.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from drive.models import DriveNode, DrivePublicLink
from users_api.permissions import get_user_permissions

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 40


def _usuario(nome, **perms):
    u = User.objects.create_user(nome, f'{nome}@x.com', 'Senha!2345')
    p = get_user_permissions(u)
    for k, v in perms.items():
        setattr(p, k, v)
    p.save()
    return u


@override_settings(RATELIMIT_ENABLE=False)
class LinkPublicoTest(APITestCase):
    def setUp(self):
        self.dono = _usuario('dono', documentos_view=True, documentos_share=True,
                             documentos_public_link=True,   # o link externo tem permissão própria
                             documentos_upload=True, documentos_delete=True)
        self.client.force_authenticate(self.dono)
        self.node = DriveNode.objects.create(
            owner=self.dono, kind='file', name='foto.png', original_name='foto.png',
            file=SimpleUploadedFile('foto.png', PNG, content_type='image/png'),
            mime_type='image/png', file_size=len(PNG))

    def _ligar(self):
        return self.client.post(f'/api/drive/{self.node.id}/public-link/')

    def _token(self):
        return DrivePublicLink.objects.filter(node=self.node, revoked_at__isnull=True).first().token

    def _rota_do_arquivo(self):
        """A rota que a PÁGINA usa por baixo para buscar o arquivo."""
        return f'/api/drive/p/{self._token()}/'

    # ── o caminho feliz ────────────────────────────────────────────────────
    def test_ligar_devolve_o_endereco_da_pagina_publica(self):
        r = self._ligar()
        self.assertEqual(r.status_code, 200)
        url = r.json()['url']
        # É a PÁGINA do front (com a marca da operadora e o botão de baixar),
        # não o arquivo cru: quem recebe o link não pode cair num download seco.
        self.assertTrue(url.startswith(settings.FRONTEND_URL.rstrip('/')), url)
        self.assertIn('/p/', url)
        self.assertNotIn('/api/', url)

    def test_o_arquivo_sai_sem_login_pela_rota_da_api(self):
        self._ligar()
        url = self._rota_do_arquivo()
        anonimo = APITestCase.client_class()          # sem autenticação nenhuma
        resp = anonimo.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'image/png')
        self.assertIn('inline', resp['Content-Disposition'])
        self.assertEqual(b''.join(resp.streaming_content), PNG)

    def test_ligar_duas_vezes_devolve_o_mesmo_endereco(self):
        # O botão é "copiar o link", não "gerar mais um".
        primeiro = self._ligar().json()['url']
        self.assertEqual(self._ligar().json()['url'], primeiro)
        self.assertEqual(self.node.public_links.count(), 1)

    def test_download_forcado_vira_anexo(self):
        self._ligar()
        resp = APITestCase.client_class().get(self._rota_do_arquivo() + '?download=1')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('attachment', resp['Content-Disposition'])

    def test_conta_as_aberturas(self):
        self._ligar()
        url = self._rota_do_arquivo()
        anonimo = APITestCase.client_class()
        anonimo.get(url); anonimo.get(url)
        self.assertEqual(DrivePublicLink.objects.get(node=self.node).opens, 2)

    # ── o que não pode ─────────────────────────────────────────────────────
    def test_desligar_derruba_o_endereco_na_hora(self):
        self._ligar()
        url = self._rota_do_arquivo()
        self.assertEqual(self.client.delete(f'/api/drive/{self.node.id}/public-link/').status_code, 200)
        self.assertEqual(APITestCase.client_class().get(url).status_code, 404)

    def test_religar_gera_endereco_novo_e_o_antigo_nao_volta(self):
        self._ligar()
        antigo = self._rota_do_arquivo()
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        self._ligar()
        novo = self._rota_do_arquivo()
        self.assertNotEqual(novo, antigo)
        self.assertEqual(APITestCase.client_class().get(antigo).status_code, 404)
        self.assertEqual(APITestCase.client_class().get(novo).status_code, 200)

    def test_mandar_para_a_lixeira_fecha_o_endereco(self):
        """Quem exclui um documento espera que ele PARE de ser acessível — e não
        que siga aberto para o mundo até o expurgo dos 30 dias."""
        self._ligar()
        url = self._rota_do_arquivo()
        self.assertEqual(self.client.delete(f'/api/drive/{self.node.id}/').status_code, 204)
        self.assertEqual(APITestCase.client_class().get(url).status_code, 404)

    def test_desligar_derruba_todos_os_enderecos_daquele_arquivo(self):
        """A action nunca cria dois links ativos, mas um script de manutenção ou
        uma corrida podem. "Desliguei o link" tem de significar que NENHUM
        endereço daquele arquivo abre."""
        self._ligar()
        primeiro = self._rota_do_arquivo()
        extra = DrivePublicLink.objects.create(node=self.node, created_by=self.dono)
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        self.assertEqual(APITestCase.client_class().get(primeiro).status_code, 404)
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{extra.token}/').status_code, 404)

    def test_token_inexistente_da_404_e_nao_403(self):
        # 403 confirmaria que aquele endereço um dia existiu.
        self.assertEqual(APITestCase.client_class().get('/api/drive/p/naoexiste/').status_code, 404)

    def test_sem_a_permissao_de_link_externo_nao_cria_link(self):
        # Com documentos_share ligado de propósito: compartilhar com um colega
        # NÃO é abrir o arquivo para a internet.
        outro = _usuario('semshare', documentos_view=True, documentos_upload=True,
                         documentos_share=True)
        self.client.force_authenticate(outro)
        node = DriveNode.objects.create(owner=outro, kind='file', name='a.png',
                                        file=SimpleUploadedFile('a.png', PNG))
        self.assertEqual(self.client.post(f'/api/drive/{node.id}/public-link/').status_code, 403)

    def test_nao_da_para_abrir_arquivo_de_outro_dono(self):
        alheio = _usuario('alheio', documentos_view=True, documentos_share=True,
                          documentos_public_link=True)
        node = DriveNode.objects.create(owner=alheio, kind='file', name='b.png',
                                        file=SimpleUploadedFile('b.png', PNG))
        # `get_queryset` limita ao dono: para quem não é, o arquivo nem existe.
        self.assertEqual(self.client.post(f'/api/drive/{node.id}/public-link/').status_code, 404)

    def test_pasta_tambem_tem_link_publico(self):
        """Passou a ter em 25/09/2026, para o combo pré-viagem: o guia recebe
        cinco ou seis PDFs num endereço só. O que o link de pasta mostra (e o
        que ele recusa) está em `drive/tests_link_de_pasta.py`."""
        pasta = DriveNode.objects.create(owner=self.dono, kind='folder', name='Pasta')
        r = self.client.post(f'/api/drive/{pasta.id}/public-link/')
        self.assertEqual(r.status_code, 200, r.content)

    def test_arquivo_com_bytes_de_html_nunca_abre_inline(self):
        """Stored XSS: servido inline na origem da API, o HTML executaria ali."""
        veneno = DriveNode.objects.create(
            owner=self.dono, kind='file', name='nota.png', original_name='nota.png',
            file=SimpleUploadedFile('nota.png', b'<html><script>alert(1)</script>',
                                    content_type='image/png'),
            mime_type='image/png')
        self.client.post(f'/api/drive/{veneno.id}/public-link/')
        tk = DrivePublicLink.objects.filter(node=veneno, revoked_at__isnull=True).first().token
        resp = APITestCase.client_class().get(f'/api/drive/p/{tk}/')
        self.assertEqual(resp['Content-Type'], 'application/octet-stream')
        self.assertIn('attachment', resp['Content-Disposition'])
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')

    def test_link_publico_nao_pode_ser_guardado_por_proxy(self):
        self._ligar()
        resp = APITestCase.client_class().get(self._rota_do_arquivo())
        self.assertIn('no-store', resp['Cache-Control'])

    def test_tokens_sao_imprevisiveis_e_longos(self):
        outro = DriveNode.objects.create(owner=self.dono, kind='file', name='c.png',
                                         file=SimpleUploadedFile('c.png', PNG))
        a = self._ligar().json()['url']
        b = self.client.post(f'/api/drive/{outro.id}/public-link/').json()['url']
        self.assertNotEqual(a, b)
        for link in DrivePublicLink.objects.all():
            self.assertGreaterEqual(len(link.token), 40)

    # ── o que a tela precisa saber ─────────────────────────────────────────
    def test_a_listagem_diz_quais_arquivos_estao_abertos_para_fora(self):
        r = self.client.get('/api/drive/')
        achado = next(n for n in r.json()['nodes'] if n['id'] == self.node.id)
        self.assertIsNone(achado['public_url'])
        self._ligar()
        r = self.client.get('/api/drive/')
        achado = next(n for n in r.json()['nodes'] if n['id'] == self.node.id)
        self.assertTrue(achado['public_url'])

    def test_ligar_e_desligar_ficam_na_auditoria(self):
        from audit.models import AuditLog
        self._ligar()
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        registros = AuditLog.objects.filter(object_id=self.node.id, model_name='DriveNode')
        textos = ' '.join(str(r.changes) for r in registros)
        self.assertIn('ligado', textos)
        self.assertIn('desligado', textos)


@override_settings(RATELIMIT_ENABLE=False)
class InfoDaPaginaPublicaTest(APITestCase):
    """O que a página do link público recebe para se montar — e o que ela NÃO
    pode receber."""

    def setUp(self):
        self.dono = _usuario('dono2', documentos_view=True, documentos_share=True,
                             documentos_public_link=True,
                             documentos_upload=True, documentos_delete=True)
        self.client.force_authenticate(self.dono)
        self.node = DriveNode.objects.create(
            owner=self.dono, kind='file', name='foto.png', original_name='foto.png',
            file=SimpleUploadedFile('foto.png', PNG, content_type='image/png'),
            mime_type='image/png', file_size=len(PNG))
        self.client.post(f'/api/drive/{self.node.id}/public-link/')
        self.token = DrivePublicLink.objects.get(node=self.node).token

    def _info(self):
        return APITestCase.client_class().get(f'/api/drive/p/{self.token}/info/')

    def test_traz_o_que_a_pagina_precisa(self):
        r = self._info()
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d['name'], 'foto.png')
        self.assertEqual(d['ext'], 'png')
        self.assertTrue(d['is_image'])
        self.assertEqual(d['size'], len(PNG))
        self.assertEqual(d['file_url'], f'/api/drive/p/{self.token}/')

    def test_nao_conta_nada_sobre_o_sistema(self):
        """Quem abre está FORA da operadora: dono, pasta e ids seriam entregar o
        organograma junto com o documento."""
        d = self._info().json()
        for proibido in ('owner', 'owner_name', 'id', 'parent', 'shared_with',
                         'created_at', 'updated_at', 'download_url', 'preview_url'):
            self.assertNotIn(proibido, d, proibido)
        # O nome de quem é dono não pode aparecer em canto nenhum da resposta.
        # (Não dá para procurar o ID numérico: um dígito solto casa com o token.)
        self.assertNotIn('dono2', str(d))
        # E a resposta é só o combinado — nada de campo novo entrando sem querer.
        self.assertEqual(set(d), {'name', 'size', 'ext', 'doc_kind', 'is_image',
                                  'is_pdf', 'file_url', 'thumb_url'})

    def test_link_desligado_nao_tem_info(self):
        self.client.delete(f'/api/drive/{self.node.id}/public-link/')
        self.assertEqual(self._info().status_code, 404)

    def test_token_inventado_nao_tem_info(self):
        self.assertEqual(APITestCase.client_class().get('/api/drive/p/xxx/info/').status_code, 404)

    def test_miniatura_so_existe_se_ja_tiver_sido_gerada(self):
        """A página pública não dispara geração de miniatura — seria trabalho
        pesado disparado por quem não tem login."""
        r = APITestCase.client_class().get(f'/api/drive/p/{self.token}/thumb/')
        self.assertEqual(r.status_code, 404)   # este nó não tem thumb salva


@override_settings(RATELIMIT_ENABLE=False)
class PrazoDoLinkTest(APITestCase):
    """O prazo é OPCIONAL e o padrão é NUNCA expirar.

    Um link que morre sozinho sem ninguém ter pedido é pior do que um que fica:
    quem mandou o endereço para um cliente descobre pelo cliente que ele parou
    de funcionar.
    """
    def setUp(self):
        self.dono = _usuario('dono3', documentos_view=True, documentos_share=True,
                             documentos_public_link=True, documentos_upload=True)
        self.client.force_authenticate(self.dono)
        self.node = DriveNode.objects.create(
            owner=self.dono, kind='file', name='foto.png', original_name='foto.png',
            file=SimpleUploadedFile('foto.png', PNG, content_type='image/png'))

    def _ligar(self, **corpo):
        return self.client.post(f'/api/drive/{self.node.id}/public-link/', corpo, format='json')

    def _link(self):
        return DrivePublicLink.objects.filter(node=self.node, revoked_at__isnull=True).first()

    def test_por_padrao_nao_expira(self):
        r = self._ligar()
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()['expires_at'])
        self.assertIsNone(self._link().expires_at)

    def test_com_prazo_grava_a_data(self):
        self._ligar(dias=7)
        link = self._link()
        self.assertIsNotNone(link.expires_at)
        faltam = (link.expires_at - timezone.now()).days
        self.assertIn(faltam, (6, 7))

    def test_passado_o_prazo_o_endereco_para_de_abrir(self):
        self._ligar(dias=7)
        link = self._link()
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{link.token}/').status_code, 200)
        # Anda o relógio: o prazo venceu ontem.
        link.expires_at = timezone.now() - timedelta(days=1)
        link.save(update_fields=['expires_at'])
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{link.token}/').status_code, 404)
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{link.token}/info/').status_code, 404)

    def test_link_sem_prazo_continua_valendo_muito_depois(self):
        """A regressão que importa: sem prazo, nada pode desligá-lo com o tempo."""
        self._ligar()
        link = self._link()
        link.created_at = timezone.now() - timedelta(days=900)
        link.save(update_fields=['created_at'])
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{link.token}/').status_code, 200)

    def test_da_para_mudar_o_prazo_sem_trocar_o_endereco(self):
        endereco = self._ligar().json()['url']
        self.assertEqual(self._ligar(dias=30).json()['url'], endereco)
        self.assertIsNotNone(self._link().expires_at)
        # E voltar para "sem prazo".
        self.assertEqual(self._ligar(dias=0).json()['url'], endereco)
        self.assertIsNone(self._link().expires_at)

    def test_link_expirado_nao_ressuscita_no_endereco_antigo(self):
        self._ligar(dias=7)
        antigo = self._link()
        antigo.expires_at = timezone.now() - timedelta(days=1)
        antigo.save(update_fields=['expires_at'])
        novo_url = self._ligar().json()['url']
        self.assertNotIn(antigo.token, novo_url, 'o endereço morto voltou a valer')
        self.assertEqual(APITestCase.client_class().get(f'/api/drive/p/{antigo.token}/').status_code, 404)

    def test_a_tela_sabe_que_o_link_expirou(self):
        self._ligar(dias=7)
        link = self._link()
        link.expires_at = timezone.now() - timedelta(days=1)
        link.save(update_fields=['expires_at'])
        r = self.client.get('/api/drive/')
        item = next(n for n in r.json()['nodes'] if n['id'] == self.node.id)
        self.assertIsNone(item['public_url'], 'a tela mostraria como aberto um link que já morreu')

    def test_prazo_invalido_e_recusado(self):
        self.assertEqual(self._ligar(dias=-5).status_code, 400)
        self.assertEqual(self._ligar(dias='amanhã').status_code, 400)
        self.assertEqual(self._ligar(dias=99999).status_code, 400)


@override_settings(RATELIMIT_ENABLE=False)
class ValidadePorDataTest(APITestCase):
    """Dizer "vale por 10 dias" e "vale até 10/11" são as duas perguntas que
    aparecem na vida real — as duas têm de funcionar."""

    def setUp(self):
        self.dono = _usuario('dono4', documentos_view=True, documentos_share=True,
                             documentos_public_link=True, documentos_upload=True)
        self.client.force_authenticate(self.dono)
        self.node = DriveNode.objects.create(
            owner=self.dono, kind='file', name='foto.png',
            file=SimpleUploadedFile('foto.png', PNG, content_type='image/png'))

    def _ligar(self, **corpo):
        return self.client.post(f'/api/drive/{self.node.id}/public-link/', corpo, format='json')

    def _link(self):
        return DrivePublicLink.objects.filter(node=self.node, revoked_at__isnull=True).first()

    def test_ate_uma_data_vale_o_dia_inteiro(self):
        dia = (timezone.localdate() + timedelta(days=20))
        self.assertEqual(self._ligar(ate=dia.isoformat()).status_code, 200)
        expira = timezone.localtime(self._link().expires_at)
        self.assertEqual(expira.date(), dia)
        # "até 10/11" não pode morrer à meia-noite do dia 10.
        self.assertEqual((expira.hour, expira.minute), (23, 59))

    def test_data_no_passado_e_recusada(self):
        ontem = (timezone.localdate() - timedelta(days=1)).isoformat()
        r = self._ligar(ate=ontem)
        self.assertEqual(r.status_code, 400)
        self.assertIn('passou', r.json()['error'])

    def test_data_sem_sentido_e_recusada(self):
        self.assertEqual(self._ligar(ate='qualquer coisa').status_code, 400)
        self.assertEqual(self._ligar(ate=(timezone.localdate() + timedelta(days=4000)).isoformat()).status_code, 400)

    def test_a_data_manda_quando_vem_junto_com_dias(self):
        # A data é a mais específica das duas.
        dia = (timezone.localdate() + timedelta(days=45))
        self._ligar(dias=7, ate=dia.isoformat())
        self.assertEqual(timezone.localtime(self._link().expires_at).date(), dia)

    def test_dias_avulso_continua_valendo(self):
        self._ligar(dias=10)
        faltam = (self._link().expires_at - timezone.now()).days
        self.assertIn(faltam, (9, 10))

    def test_nenhum_dos_dois_e_para_sempre(self):
        self._ligar()
        self.assertIsNone(self._link().expires_at)
