"""A PORTA PELA QUAL O CLIENTE MANDA O DOCUMENTO.

A agência precisa do passaporte e não o tem. Em vez de pedir por WhatsApp, ela
gera um endereço (ou um QR) que abre uma página só de envio. É a segunda porta
do sistema aberta a quem não tem conta — e a PRIMEIRA QUE ESCREVE.

Estes testes são o gabarito de segurança dessa porta, no mesmo espírito de
`drive/tests_public_link.py`: cada um existe porque a falta dele é uma falha
conhecida.
"""
import io
import secrets
from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from agencies.models import Agency
from config_api.models import (CustomDocType, CustomDocField,
                               ConfigCountry, ConfigState, ConfigCity)
from passengers.models import Passenger, PassengerDocument, DocumentRequest
from users_api.models import UserPermissions


def _jpeg():
    """Um JPEG de verdade — o upload valida pelos BYTES, não pela extensão."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (60, 40), (10, 20, 30)).save(buf, format='JPEG')
    return SimpleUploadedFile('passaporte.jpg', buf.getvalue(), content_type='image/jpeg')


class PedidoDeDocumentoTest(TestCase):
    def setUp(self):
        # O teto por IP é do sistema, não deste teste: os contadores do throttle
        # vivem no cache e vazariam de um teste para o outro (o segundo veria
        # 429 sem ter feito nada). O que ESTE arquivo prova é o limite por
        # PEDIDO — cinco erros queimam —, que é o que protege de verdade.
        cache.clear()
        self.op = User.objects.create_user('op', 'op@x.com', 'pw12345678')
        self.op.is_superuser = True; self.op.is_staff = True; self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient()
        self.client.force_authenticate(self.op)
        self.ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(full_name='Afonso Antonio Dick',
                                            first_name='Afonso', birth_date=date(1957, 4, 4))
        self.pax.agencies.add(self.ag)
        # O tipo e seus campos obrigatórios vivem em Configurações.
        t = CustomDocType.objects.create(key='passport', label='Passaporte')
        for k, lab, req in (('doc_number', 'Número', True), ('issued_date', 'Emissão', True),
                            ('expiry_date', 'Validade', True), ('issued_by', 'País emissor', True)):
            CustomDocField.objects.create(doc_type=t, key=k, label=lab, required=req)

    def _pedir(self, tipos=('passport',)):
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': self.pax.id, 'doc_types': list(tipos)}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        return r.data

    def _envio(self, **extra):
        base = {'birth_date': '1957-04-04', 'file': _jpeg(), 'doc_number': 'AB123456',
                'issued_date': '2020-01-10', 'expiry_date': '2030-01-09', 'issued_by': 'Brasil'}
        base.update(extra)
        return base

    # ── O caminho feliz ─────────────────────────────────────────────────────
    def test_o_cliente_manda_e_o_documento_entra_para_conferencia(self):
        pedido = self._pedir()
        anon = APIClient()
        r = anon.get(f'/api/passengers/doc/{pedido["token"]}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p['label'] for p in r.data['pendentes']], ['Passaporte'])
        self.assertTrue(r.data['needs_birth_date'])
        # O NOME aparece antes do segundo fator — é o que diz à pessoa que o link
        # é dela (a agência manda um para cada integrante da família, todos
        # iguais). O resto da pessoa e da viagem, não.
        # (o cadastro recalcula o nome completo a partir de primeiro + último;
        #  esta fixture só tem o primeiro)
        self.assertEqual(r.data['passenger_name'], 'AFONSO')
        self.assertNotIn('passenger', r.data)
        self.assertNotIn('birth_date', r.data)
        self.assertNotIn('agencies', r.data)

        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/verificar/',
                      {'birth_date': '1957-04-04'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['first_name'], 'AFONSO')

        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/', self._envio(), format='multipart')
        self.assertEqual(r.status_code, 201, r.data)
        doc = PassengerDocument.objects.get(passenger=self.pax)
        self.assertEqual(doc.origin, 'cliente')
        self.assertEqual(doc.review_status, 'pending')   # não vale até alguém conferir
        self.assertEqual(doc.doc_number, 'AB123456')

    def test_uso_unico_o_endereco_fecha_depois_do_envio(self):
        pedido = self._pedir()
        anon = APIClient()
        anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/', self._envio(), format='multipart')
        # Segunda tentativa: o mesmo 404 de um endereço que nunca existiu.
        r = anon.get(f'/api/passengers/doc/{pedido["token"]}/')
        self.assertEqual(r.status_code, 404)
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/', self._envio(), format='multipart')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 1)

    # ── O segundo fator ─────────────────────────────────────────────────────
    def test_sem_a_data_de_nascimento_nao_passa(self):
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/verificar/',
                      {'birth_date': '1980-01-01'}, format='json')
        self.assertEqual(r.status_code, 404)
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                      self._envio(birth_date='1980-01-01'), format='multipart')
        self.assertEqual(r.status_code, 404)
        self.assertEqual(PassengerDocument.objects.count(), 0)

    def test_cinco_erros_queimam_o_pedido(self):
        # O limite duro é POR PEDIDO, não por IP: um escritório inteiro sai pelo
        # mesmo IP, e quem ataca troca de IP.
        pedido = self._pedir()
        anon = APIClient()
        for _ in range(5):
            anon.post(f'/api/passengers/doc/{pedido["token"]}/verificar/',
                      {'birth_date': '1900-01-01'}, format='json')
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/verificar/',
                      {'birth_date': '1957-04-04'}, format='json')   # agora a certa
        self.assertEqual(r.status_code, 404, 'pedido queimado tem de recusar até a data certa')
        self.assertEqual(DocumentRequest.objects.get(pk=pedido['id']).situacao, 'queimado')

    def test_cadastro_sem_data_de_nascimento_vale_so_pelo_token(self):
        sem_data = Passenger.objects.create(full_name='Sem Data')
        sem_data.agencies.add(self.ag)
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': sem_data.id, 'doc_types': ['passport']}, format='json')
        self.assertFalse(r.data['requires_birth_date'])
        anon = APIClient()
        self.assertEqual(anon.get(f'/api/passengers/doc/{r.data["token"]}/').status_code, 200)

    # ── O que nega, nega igual ──────────────────────────────────────────────
    def test_token_inexistente_expirado_ou_fechado_dao_404(self):
        anon = APIClient()
        self.assertEqual(anon.get('/api/passengers/doc/naoexiste/').status_code, 404)

        pedido = DocumentRequest.objects.get(pk=self._pedir()['id'])
        pedido.expires_at = timezone.now() - timedelta(minutes=1)
        pedido.save(update_fields=['expires_at'])
        self.assertEqual(anon.get(f'/api/passengers/doc/{pedido.token}/').status_code, 404)

        outro = DocumentRequest.objects.get(pk=self._pedir()['id'])
        self.client.post(f'/api/passengers/doc-requests/{outro.id}/revoke/')
        self.assertEqual(anon.get(f'/api/passengers/doc/{outro.token}/').status_code, 404)

    def test_tokens_sao_imprevisiveis_e_longos(self):
        tokens = {self._pedir()['token'] for _ in range(5)}
        self.assertEqual(len(tokens), 5)
        for t in tokens:
            self.assertGreaterEqual(len(t), 40)

    # ── O servidor não confia no formulário ─────────────────────────────────
    def test_campo_obrigatorio_do_tipo_e_conferido_no_servidor(self):
        # A regra vivia só no front. Com a porta aberta ao cliente, o formulário
        # que chega é o que ele quiser mandar.
        pedido = self._pedir()
        anon = APIClient()
        r = anon.post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                      self._envio(doc_number=''), format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertIn('doc_number', r.data['fields'])
        self.assertEqual(PassengerDocument.objects.count(), 0)
        # E o pedido continua aberto: erro de preenchimento não queima a porta.
        self.assertEqual(DocumentRequest.objects.get(pk=pedido['id']).situacao, 'aberto')

    def test_arquivo_e_obrigatorio(self):
        pedido = self._pedir()
        envio = self._envio(); envio.pop('file')
        r = APIClient().post(f'/api/passengers/doc/{pedido["token"]}/enviar/', envio, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_arquivo_que_mente_a_extensao_e_recusado(self):
        pedido = self._pedir()
        falso = SimpleUploadedFile('foto.jpg', b'<html>oi</html>', content_type='image/jpeg')
        r = APIClient().post(f'/api/passengers/doc/{pedido["token"]}/enviar/',
                             self._envio(file=falso), format='multipart')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(PassengerDocument.objects.count(), 0)

    # ── O lado de dentro ────────────────────────────────────────────────────
    def test_pedir_documento_exige_permissao_de_upload(self):
        vend = User.objects.create_user('vend', 'v@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=vend)
        p.passengers_view_full = True; p.save()
        c = APIClient(); c.force_authenticate(vend)
        r = c.post('/api/passengers/doc-requests/',
                   {'passenger': self.pax.id, 'doc_types': ['passport']}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_agencia_nao_pede_documento_de_passageiro_de_outra(self):
        outra = Agency.objects.create(name='Agência B')
        alheio = Passenger.objects.create(full_name='De outra', birth_date=date(1990, 1, 1))
        alheio.agencies.add(outra)
        u = User.objects.create_user('ag', 'ag@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.passengers_upload_docs = True; p.passengers_view_full = True; p.save()
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=self.ag, user=u)
        c = APIClient(); c.force_authenticate(u)
        r = c.post('/api/passengers/doc-requests/',
                   {'passenger': alheio.id, 'doc_types': ['passport']}, format='json')
        self.assertEqual(r.status_code, 404)

    def test_fechar_o_pedido_nao_apaga_a_linha(self):
        pedido = self._pedir()
        self.client.post(f'/api/passengers/doc-requests/{pedido["id"]}/revoke/')
        linha = DocumentRequest.objects.get(pk=pedido['id'])
        self.assertIsNotNone(linha.revoked_at)      # o histórico fica
        self.assertEqual(linha.situacao, 'fechado')


class ConferenciaDoQueChegaTest(TestCase):
    """O que o cliente manda não vale sozinho: alguém da agência confere."""
    def setUp(self):
        cache.clear()
        self.op = User.objects.create_user('op2', 'op2@x.com', 'pw12345678')
        self.op.is_superuser = True; self.op.is_staff = True; self.op.save()
        UserPermissions.objects.get_or_create(user=self.op)
        self.client = APIClient(); self.client.force_authenticate(self.op)
        self.pax = Passenger.objects.create(full_name='Afonso', birth_date=date(1957, 4, 4))
        self.doc = PassengerDocument.objects.create(
            passenger=self.pax, doc_type='passport', file=_jpeg(), original_name='p.jpg',
            origin='cliente', review_status='pending')

    def test_aprovar_marca_quem_conferiu(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/conferir/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.data)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.review_status, 'approved')
        self.assertEqual(self.doc.reviewed_by, self.op)
        self.assertIsNotNone(self.doc.reviewed_at)

    def test_recusar_guarda_o_motivo(self):
        r = self.client.post(f'/api/passengers/documents/{self.doc.id}/conferir/',
                             {'aprovar': False, 'motivo': 'Foto ilegível'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.review_status, 'rejected')
        self.assertEqual(self.doc.review_note, 'Foto ilegível')

    def test_documento_da_agencia_nao_passa_por_conferencia(self):
        doc = PassengerDocument.objects.create(passenger=self.pax, doc_type='rg', file=_jpeg(),
                                               original_name='r.jpg')
        r = self.client.post(f'/api/passengers/documents/{doc.id}/conferir/', {}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_conferir_exige_permissao_de_edicao(self):
        u = User.objects.create_user('leitor', 'l@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.passengers_view_full = True; p.save()
        c = APIClient(); c.force_authenticate(u)
        r = c.post(f'/api/passengers/documents/{self.doc.id}/conferir/', {}, format='json')
        self.assertEqual(r.status_code, 403)


class UmLinkComVariosDocumentosTest(TestCase):
    """RG e passaporte no MESMO endereço: o cliente resolve tudo numa sentada.

    Uso único passa a querer dizer "até completar o pedido": o endereço fecha
    quando o ÚLTIMO documento chega, não no primeiro.
    """
    def setUp(self):
        cache.clear()   # ver o comentário em PedidoDeDocumentoTest.setUp
        u = User.objects.create_user('op3', 'op3@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        self.pax = Passenger.objects.create(full_name='Afonso', first_name='Afonso',
                                            birth_date=date(1957, 4, 4))
        for key, label in (('passport', 'Passaporte'), ('rg', 'Identidade')):
            t = CustomDocType.objects.create(key=key, label=label)
            CustomDocField.objects.create(doc_type=t, key='doc_number', label='Número', required=True)
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': self.pax.id, 'doc_types': ['passport', 'rg']}, format='json')
        self.assertEqual(r.status_code, 201, r.data)
        self.pedido = r.data
        self.anon = APIClient()

    def _mandar(self, tipo):
        return self.anon.post(f'/api/passengers/doc/{self.pedido["token"]}/enviar/',
                              {'birth_date': '1957-04-04', 'doc_type': tipo, 'file': _jpeg(),
                               'doc_number': 'X1'}, format='multipart')

    def test_a_pagina_recebe_a_lista_do_que_falta(self):
        r = self.anon.get(f'/api/passengers/doc/{self.pedido["token"]}/')
        self.assertEqual([p['key'] for p in r.data['pendentes']], ['passport', 'rg'])
        self.assertEqual(r.data['total'], 2)
        self.assertEqual(r.data['recebidos'], 0)

    def test_o_endereco_so_fecha_quando_o_ultimo_chega(self):
        r = self._mandar('passport')
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual([p['key'] for p in r.data['faltando']], ['rg'])
        # Ainda aberto: falta um.
        self.assertEqual(self.anon.get(f'/api/passengers/doc/{self.pedido["token"]}/').status_code, 200)

        r = self._mandar('rg')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data['faltando'], [])
        # Agora sim: mesmo 404 de um endereço que nunca existiu.
        self.assertEqual(self.anon.get(f'/api/passengers/doc/{self.pedido["token"]}/').status_code, 404)
        self.assertEqual(PassengerDocument.objects.filter(passenger=self.pax).count(), 2)

    def test_mandar_duas_vezes_o_mesmo_tipo_nao_passa(self):
        self._mandar('passport')
        self.assertEqual(self._mandar('passport').status_code, 404)
        self.assertEqual(PassengerDocument.objects.count(), 1)

    def test_tipo_que_ninguem_pediu_nao_passa(self):
        self.assertEqual(self._mandar('cnh').status_code, 404)

    def test_a_verificacao_devolve_os_campos_de_cada_documento(self):
        r = self.anon.post(f'/api/passengers/doc/{self.pedido["token"]}/verificar/',
                           {'birth_date': '1957-04-04'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual([p['key'] for p in r.data['pendentes']], ['passport', 'rg'])
        self.assertEqual(r.data['pendentes'][0]['fields'][0]['key'], 'doc_number')

    def test_tipo_repetido_no_pedido_entra_uma_vez_so(self):
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': self.pax.id, 'doc_types': ['rg', 'rg', 'passport']}, format='json')
        self.assertEqual(r.data['doc_types'], ['rg', 'passport'])


class GeografiaDaPortaPublicaTest(TestCase):
    """Os campos de lugar da página do cliente são os do sistema — e eles
    precisam da lista de países/estados/cidades. Sem sessão, ela entra pelo
    token do pedido, e só enquanto o pedido está aberto."""

    def setUp(self):
        cache.clear()   # ver o comentário em PedidoDeDocumentoTest.setUp
        u = User.objects.create_user('op4', 'op4@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        CustomDocType.objects.create(key='passport', label='Passaporte')
        self.pax = Passenger.objects.create(full_name='Iracema', first_name='Iracema',
                                            birth_date=date(1990, 5, 5))
        self.pedido = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=u, token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=48), requires_birth_date=True,
        )
        pais = ConfigCountry.objects.create(name='Brasil', code='BR')
        uf   = ConfigState.objects.create(country=pais, name='Santa Catarina', code='SC')
        ConfigCity.objects.create(state=uf, name='Florianópolis')
        self.pais, self.uf = pais, uf
        self.anon = APIClient()

    def url(self, **q):
        from urllib.parse import urlencode
        return f'/api/passengers/doc/{self.pedido.token}/lugares/?{urlencode(q)}'

    def test_pais_estado_cidade_saem_sem_login(self):
        r = self.anon.get(self.url(tipo='paises'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([c['name'] for c in r.json()], ['Brasil'])

        r = self.anon.get(self.url(tipo='estados', id=self.pais.id))
        self.assertEqual([s['name'] for s in r.json()], ['Santa Catarina'])

        r = self.anon.get(self.url(tipo='cidades', id=self.uf.id))
        self.assertEqual([c['name'] for c in r.json()], ['Florianópolis'])

    def test_o_cliente_digita_e_a_busca_responde(self):
        """O campo de lugar do link é um só: a pessoa escreve o que sabe e
        escolhe a linha, em qualquer nível. Sem sessão nenhuma."""
        r = self.anon.get(self.url(tipo='busca', q='florianopolis'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x['cidade'] for x in r.json() if x['nivel'] == 'cidade'], ['Florianópolis'])

        # sem acento, com o país junto, e ainda acha
        r = self.anon.get(self.url(tipo='busca', q='florianopolis brasil'))
        self.assertEqual([x['cidade'] for x in r.json() if x['nivel'] == 'cidade'], ['Florianópolis'])

        # o campo "só país" não recebe cidade nenhuma
        r = self.anon.get(self.url(tipo='busca', q='brasil', niveis='pais'))
        self.assertTrue(all(x['nivel'] == 'pais' for x in r.json()), r.json())

    def test_a_busca_do_link_nao_abre_outra_porta(self):
        """Ela responde geografia e nada mais — e só enquanto o pedido está
        aberto, como o resto do fluxo."""
        r = self.anon.get(self.url(tipo='busca', q='florianopolis'))
        for item in r.json():
            self.assertEqual(set(item) - {'nivel', 'id', 'pais', 'sigla_pais', 'estado', 'uf', 'cidade'}, set())
        from django.utils import timezone
        self.pedido.revoked_at = timezone.now()
        self.pedido.save(update_fields=['revoked_at'])
        self.assertEqual(self.anon.get(self.url(tipo='busca', q='florianopolis')).status_code, 404)

    def test_so_geografia_passa_por_essa_porta(self):
        """Um `tipo` que ninguém previu não vira consulta nenhuma: 404, como
        todo o resto do fluxo público."""
        for tipo in ('passageiros', 'documentos', '', 'estados'):   # 'estados' sem id
            self.assertEqual(self.anon.get(self.url(tipo=tipo)).status_code, 404, tipo)

    def test_pedido_fechado_nao_serve_mais_nada(self):
        self.pedido.revoked_at = timezone.now(); self.pedido.save()
        self.assertEqual(self.anon.get(self.url(tipo='paises')).status_code, 404)

    def test_campos_dizem_o_subtipo_do_lugar(self):
        """É o `subtype` que decide se "país emissor" é só país, país+estado ou
        país+estado+cidade — a página não pode adivinhar."""
        t = CustomDocType.objects.get(key='passport')
        CustomDocField.objects.create(doc_type=t, key='issued_by', label='País emissor',
                                      field_type='country', subtype='country_only', required=True)
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/verificar/',
                           {'birth_date': '1990-05-05'}, format='json')
        self.assertEqual(r.status_code, 200)
        campo = r.json()['pendentes'][0]['fields'][0]
        self.assertEqual(campo['type'], 'country')
        self.assertEqual(campo['subtype'], 'country_only')


class ListagemMostraOQueFaltaConferirTest(TestCase):
    """Conferir é trabalho de rotina: a listagem de passageiros diz quem tem
    documento esperando, para não ser preciso abrir cadastro por cadastro."""

    def setUp(self):
        cache.clear()   # ver o comentário em PedidoDeDocumentoTest.setUp
        u = User.objects.create_user('op5', 'op5@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        self.client = APIClient(); self.client.force_authenticate(u)
        CustomDocType.objects.create(key='passport', label='Passaporte')
        self.com = Passenger.objects.create(full_name='Com pendência')
        self.sem = Passenger.objects.create(full_name='Sem pendência')
        self.doc = PassengerDocument.objects.create(
            passenger=self.com, doc_type='passport', issued_by='Brasil',
            file=SimpleUploadedFile('p.webp', b'x', content_type='image/webp'),
            origin='cliente', review_status='pending')
        # Documento da agência (não passa por conferência) não conta.
        PassengerDocument.objects.create(
            passenger=self.sem, doc_type='passport',
            file=SimpleUploadedFile('q.webp', b'x', content_type='image/webp'))

    def linhas(self):
        r = self.client.get('/api/passengers/')
        self.assertEqual(r.status_code, 200)
        dados = r.json()
        return {p['full_name']: p for p in (dados.get('results') or dados)}

    def test_a_linha_diz_o_que_espera_conferencia(self):
        linhas = self.linhas()
        pendentes = linhas['COM PENDÊNCIA']['docs_a_conferir']
        self.assertEqual(len(pendentes), 1)
        self.assertEqual(pendentes[0]['id'], self.doc.id)
        self.assertEqual(pendentes[0]['doc_type_label'], 'Passaporte')
        # O mesmo nome que a ficha do passageiro mostra.
        self.assertEqual(pendentes[0]['display_name'], 'Passaporte — Brasil')
        # Documento da agência não entra: ele não passa por conferência.
        self.assertEqual(linhas['SEM PENDÊNCIA']['docs_a_conferir'], [])

    def test_conferido_sai_da_lista(self):
        self.client.post(f'/api/passengers/documents/{self.doc.id}/conferir/',
                         {'aprovar': True}, format='json')
        self.assertEqual(self.linhas()['COM PENDÊNCIA']['docs_a_conferir'], [])


class FichaDeUmDocumentoTest(TestCase):
    """A conferência aberta da LISTAGEM só tem o id do documento — a ficha vem
    por esta porta. Ela existia só como 405 até a listagem precisar dela."""

    def setUp(self):
        cache.clear()   # ver o comentário em PedidoDeDocumentoTest.setUp
        self.u = User.objects.create_user('op6', 'op6@x.com', 'pw12345678')
        self.u.is_superuser = True; self.u.is_staff = True; self.u.save()
        UserPermissions.objects.get_or_create(user=self.u)
        CustomDocType.objects.create(key='passport', label='Passaporte')
        self.ag = Agency.objects.create(name='Agência A')
        self.pax = Passenger.objects.create(full_name='Iracema')
        self.pax.agencies.add(self.ag)
        self.doc = PassengerDocument.objects.create(
            passenger=self.pax, doc_type='passport', doc_number='AB123', issued_by='Brasil',
            mime_type='image/webp',
            file=SimpleUploadedFile('p.webp', b'x', content_type='image/webp'),
            origin='cliente', review_status='pending')
        self.client = APIClient(); self.client.force_authenticate(self.u)

    def test_a_ficha_traz_o_que_a_conferencia_mostra(self):
        r = self.client.get(f'/api/passengers/documents/{self.doc.id}/')
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d['doc_number'], 'AB123')
        self.assertEqual(d['display_name'], 'Passaporte — Brasil')
        self.assertEqual(d['review_status'], 'pending')
        self.assertTrue(d['preview_url'])

    def test_documento_de_outra_agencia_nao_abre(self):
        """O mesmo isolamento do download: por id não se vaza documento alheio."""
        outra = Agency.objects.create(name='Outra')
        u = User.objects.create_user('ag2', 'ag2@x.com', 'pw12345678')
        p, _ = UserPermissions.objects.get_or_create(user=u)
        p.passengers_view_full = True; p.save()
        from agencies.models import AgencyMember
        AgencyMember.objects.create(agency=outra, user=u)
        c = APIClient(); c.force_authenticate(u)
        self.assertIn(c.get(f'/api/passengers/documents/{self.doc.id}/').status_code, (403, 404))


class PortaPublicaAguentaAbusoTest(TestCase):
    """O que um endereço em mãos erradas NÃO consegue fazer.

    O link é a autorização — então tudo o que ele permite tem que ser pouco, e
    tudo o que ele nega tem que negar igual.
    """

    def setUp(self):
        cache.clear()   # ver o comentário em PedidoDeDocumentoTest.setUp
        u = User.objects.create_user('op7', 'op7@x.com', 'pw12345678')
        u.is_superuser = True; u.is_staff = True; u.save()
        UserPermissions.objects.get_or_create(user=u)
        CustomDocType.objects.create(key='passport', label='Passaporte')
        self.pax = Passenger.objects.create(full_name='Iracema Silva', first_name='Iracema',
                                            birth_date=date(1990, 5, 5))
        self.pedido = DocumentRequest.objects.create(
            passenger=self.pax, doc_types=['passport'], created_by=u, token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=48), requires_birth_date=True,
        )
        self.anon = APIClient()

    def test_o_que_sai_pela_porta_publica_nao_fica_em_cache(self):
        """Um proxy no meio, o cache do navegador ou o botão "voltar" guardariam
        o nome do passageiro — e o link costuma ser aberto em telefone e
        computador emprestados."""
        r = self.anon.get(f'/api/passengers/doc/{self.pedido.token}/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-store', r['Cache-Control'])
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/verificar/',
                           {'birth_date': '1990-05-05'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertIn('no-store', r['Cache-Control'])

    def test_queimado_nao_abre_nem_com_a_data_certa(self):
        """O limite duro é por PEDIDO: depois de cinco erros, acertar não vale
        mais — senão bastaria persistir."""
        for _ in range(DocumentRequest.ERROS_ATE_QUEIMAR):
            self.anon.post(f'/api/passengers/doc/{self.pedido.token}/verificar/',
                           {'birth_date': '1900-01-01'}, format='json')
        r = self.anon.post(f'/api/passengers/doc/{self.pedido.token}/verificar/',
                           {'birth_date': '1990-05-05'}, format='json')
        self.assertEqual(r.status_code, 404)
        # E a porta inteira fecha junto, não só a verificação.
        self.assertEqual(self.anon.get(f'/api/passengers/doc/{self.pedido.token}/').status_code, 404)

    def test_a_data_errada_conta_erro_em_qualquer_formato(self):
        """Mandar '05/05/1990', vazio ou lixo não é uma tentativa de graça."""
        for valor in ('05/05/1990', '', 'x', None, '1990-05-06'):
            self.anon.post(f'/api/passengers/doc/{self.pedido.token}/verificar/',
                           {'birth_date': valor}, format='json')
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.failed_checks, 5)
        self.assertTrue(self.pedido.queimado)

    def test_o_token_de_um_pedido_nao_abre_o_de_outro_passageiro(self):
        outro = Passenger.objects.create(full_name='Outro', birth_date=date(1990, 5, 5))
        p2 = DocumentRequest.objects.create(
            passenger=outro, doc_types=['passport'], token=secrets.token_urlsafe(32),
            expires_at=timezone.now() + timedelta(hours=48), requires_birth_date=True)
        # Acertar a data do OUTRO não diz nada sobre este pedido: cada endereço
        # responde só pelo passageiro dele.
        r = self.anon.post(f'/api/passengers/doc/{p2.token}/verificar/',
                           {'birth_date': '1990-05-05'}, format='json')
        self.assertEqual(r.json()['first_name'], 'OUTRO')

    def test_nada_de_sessao_e_nada_de_cookie_de_login(self):
        """A porta pública não cria sessão: um link não pode virar um pé dentro
        do sistema."""
        r = self.anon.get(f'/api/passengers/doc/{self.pedido.token}/')
        self.assertNotIn('sessionid', r.cookies)
        self.assertNotIn('csrftoken', r.cookies)


class NomeNaPaginaDoClienteTest(PedidoDeDocumentoTest):
    """De quem é este link — a pergunta que a página não respondia.

    A agência gera um endereço por integrante da família; todos abrem a mesma
    tela pedindo "a data de nascimento do passageiro". Sem o nome, quem recebe
    quatro links não sabe qual é o seu, e digita a data errada — que ainda por
    cima gasta uma das cinco tentativas antes de o pedido queimar.
    """

    def test_o_nome_vem_na_abertura_do_link(self):
        self.pax.last_name = 'Antonio Dick'
        self.pax.save()
        pedido = self._pedir()
        r = APIClient().get(f'/api/passengers/doc/{pedido["token"]}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['passenger_name'], 'AFONSO ANTONIO DICK')

    def test_cadastro_so_com_primeiro_nome_ainda_diz_de_quem_e(self):
        pax = Passenger.objects.create(first_name='Marina', birth_date=date(1990, 5, 2))
        pax.agencies.add(self.ag)
        r = self.client.post('/api/passengers/doc-requests/',
                             {'passenger': pax.id, 'doc_types': ['passport']}, format='json')
        info = APIClient().get(f'/api/passengers/doc/{r.data["token"]}/')
        self.assertEqual(info.data['passenger_name'], 'MARINA')

    def test_link_fechado_continua_nao_contando_nada(self):
        """A porta fechada responde 404 — sem nome, sem nada."""
        pedido = self._pedir()
        DocumentRequest.objects.filter(token=pedido['token']).update(revoked_at=timezone.now())
        r = APIClient().get(f'/api/passengers/doc/{pedido["token"]}/')
        self.assertEqual(r.status_code, 404)
        self.assertNotIn('passenger_name', r.data or {})
