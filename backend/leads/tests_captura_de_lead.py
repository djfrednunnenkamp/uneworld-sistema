"""A porta pública dos leads — o que ela aceita, o que ela recusa e o que ela
se recusa a deixar o visitante escolher.

Este é o único endpoint do sistema em que qualquer pessoa da internet grava
uma linha no banco sem token nenhum na mão. Os testes abaixo existem para que
essa frase continue tendo o alcance pequeno que ela tem hoje: se um dia
alguém trocar o `LeadPublicoSerializer` por um `ModelSerializer`, ou abrir o
POST do ViewSet interno, é aqui que o aviso aparece.

`cache.clear()` no setUp porque os contadores de throttle vivem no cache e
vazam de um teste para o outro.
"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from itineraries.models import Itinerary
from leads.models import Lead
from users_api.models import UserPermissions

User = get_user_model()

CAPTURAR = '/api/leads/capturar/'


class CapturaPublicaTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()   # de propósito: ninguém autenticado

    def _valido(self, **extra):
        base = {
            'perfil': 'viajante', 'origem': 'contato',
            'nome': 'Maria Silva', 'email': 'maria@exemplo.com',
            'telefone': '(51) 99999-0000', 'cidade': 'Porto Alegre / RS',
        }
        base.update(extra)
        return base

    def test_visitante_anonimo_consegue_deixar_contato(self):
        r = self.client.post(CAPTURAR, self._valido(), format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data, {'ok': True})

        lead = Lead.objects.get()
        self.assertEqual(lead.nome, 'Maria Silva')
        self.assertEqual(lead.perfil, 'viajante')
        self.assertEqual(lead.status, 'novo')

    def test_a_resposta_nao_devolve_o_registro(self):
        """Quem posta daqui não tem por que saber o id de nada."""
        r = self.client.post(CAPTURAR, self._valido(), format='json')
        self.assertNotIn('id', r.data)

    def test_sem_email_e_sem_telefone_nao_entra(self):
        r = self.client.post(CAPTURAR, self._valido(email='', telefone=''), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Lead.objects.exists())

    def test_sem_nome_nao_entra(self):
        r = self.client.post(CAPTURAR, self._valido(nome='   '), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Lead.objects.exists())

    def test_perfil_fora_da_lista_nao_entra(self):
        r = self.client.post(CAPTURAR, self._valido(perfil='administrador'), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Lead.objects.exists())

    def test_o_visitante_nao_escolhe_situacao_nem_responsavel(self):
        """Campos do ATENDIMENTO interno não existem na porta pública: mandá-los
        não pode nem gravar, nem derrubar o envio."""
        chefe = User.objects.create_user('chefe', 'chefe@x.com', 'pw12345678')
        r = self.client.post(CAPTURAR, self._valido(
            status='convertido', responsavel=chefe.pk,
            observacoes='me atendam primeiro', ip='1.2.3.4',
        ), format='json')
        self.assertEqual(r.status_code, 201)

        lead = Lead.objects.get()
        self.assertEqual(lead.status, 'novo')
        self.assertIsNone(lead.responsavel)
        self.assertEqual(lead.observacoes, '')
        self.assertNotEqual(lead.ip, '1.2.3.4')   # o IP é o que o servidor viu

    def test_armadilha_responde_sucesso_e_nao_grava(self):
        """O robô precisa ir embora achando que funcionou — erro faz ele tentar
        de novo."""
        r = self.client.post(CAPTURAR, self._valido(website='http://spam.example'), format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data, {'ok': True})
        self.assertFalse(Lead.objects.exists())

    def test_roteiro_existente_vira_vinculo(self):
        roteiro = Itinerary.objects.create(name='China Extraordinária')
        r = self.client.post(CAPTURAR, self._valido(
            origem='roteiro', roteiro_id=roteiro.pk, roteiro_titulo='China Extraordinária',
        ), format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Lead.objects.get().roteiro_id, roteiro.pk)

    def test_roteiro_inexistente_nao_derruba_o_contato(self):
        """O id vem do navegador. Um id errado não pode custar o lead — o
        título em texto preserva o contexto."""
        r = self.client.post(CAPTURAR, self._valido(
            origem='roteiro', roteiro_id=987654, roteiro_titulo='Alpes Europeus',
        ), format='json')
        self.assertEqual(r.status_code, 201)

        lead = Lead.objects.get()
        self.assertIsNone(lead.roteiro)
        self.assertEqual(lead.roteiro_titulo, 'Alpes Europeus')

    def test_apagar_o_roteiro_nao_apaga_o_lead(self):
        roteiro = Itinerary.objects.create(name='Marrocos')
        self.client.post(CAPTURAR, self._valido(roteiro_id=roteiro.pk,
                                                roteiro_titulo='Marrocos'), format='json')
        roteiro.delete()

        lead = Lead.objects.get()
        self.assertIsNone(lead.roteiro)
        self.assertEqual(lead.roteiro_titulo, 'Marrocos')

    def test_o_teto_por_ip_corta_o_excesso(self):
        for _ in range(20):
            self.client.post(CAPTURAR, self._valido(), format='json')
        r = self.client.post(CAPTURAR, self._valido(), format='json')
        self.assertEqual(r.status_code, 429)


class AtendimentoInternoTest(TestCase):
    def setUp(self):
        cache.clear()
        self.lead = Lead.objects.create(perfil='agencia', origem='roteiro',
                                        nome='Agência Teste', email='ag@x.com')
        self.client = APIClient()

    def _usuario(self, **perms):
        u = User.objects.create_user(f'u{id(perms)}', 'u@x.com', 'pw12345678')
        UserPermissions.objects.update_or_create(user=u, defaults=perms)
        return u

    def test_sem_permissao_nao_ve_a_lista(self):
        self.client.force_authenticate(self._usuario())
        self.assertEqual(self.client.get('/api/leads/').status_code, 403)

    def test_quem_tem_leads_view_ve_a_lista(self):
        self.client.force_authenticate(self._usuario(leads_view=True))
        r = self.client.get('/api/leads/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['count'], 1)

    def test_o_atendimento_muda_situacao_mas_nao_reescreve_o_que_a_pessoa_digitou(self):
        self.client.force_authenticate(self._usuario(leads_view=True, leads_edit=True))
        r = self.client.patch(f'/api/leads/{self.lead.pk}/',
                              {'status': 'em_atendimento', 'observacoes': 'liguei',
                               'nome': 'Nome Trocado'}, format='json')
        self.assertEqual(r.status_code, 200)

        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'em_atendimento')
        self.assertEqual(self.lead.observacoes, 'liguei')
        self.assertEqual(self.lead.nome, 'Agência Teste')   # histórico, não se edita

    def test_nao_se_cadastra_lead_a_mao(self):
        self.client.force_authenticate(self._usuario(leads_view=True, leads_edit=True))
        r = self.client.post('/api/leads/', {'perfil': 'viajante', 'nome': 'X'}, format='json')
        self.assertEqual(r.status_code, 405)

    def test_filtro_por_data_valida_funciona(self):
        self.client.force_authenticate(self._usuario(leads_view=True))
        hoje = timezone.localdate(self.lead.created_at).isoformat()
        r = self.client.get('/api/leads/', {'de': hoje, 'ate': hoje})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['count'], 1)
        r = self.client.get('/api/leads/', {'de': '2999-01-01'})
        self.assertEqual(r.data['count'], 0)

    def test_filtro_com_data_invalida_e_400_e_nao_500(self):
        """Antes a string ia crua para o ORM e a listagem caía com 500."""
        self.client.force_authenticate(self._usuario(leads_view=True))
        for campo, valor in [('de', 'ontem'), ('ate', '2026-02-30'), ('de', '17/09/2026')]:
            r = self.client.get('/api/leads/', {campo: valor})
            self.assertEqual(r.status_code, 400, f'{campo}={valor}')
            self.assertIn(campo, r.data)

    def test_filtro_com_roteiro_que_nao_e_numero_e_400(self):
        self.client.force_authenticate(self._usuario(leads_view=True))
        r = self.client.get('/api/leads/', {'roteiro': 'abc'})
        self.assertEqual(r.status_code, 400)

    def test_o_resumo_conta_o_conjunto_inteiro(self):
        Lead.objects.create(perfil='viajante', origem='home', nome='Outro',
                            email='o@x.com', status='convertido')
        self.client.force_authenticate(self._usuario(leads_view=True))
        r = self.client.get('/api/leads/resumo/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['total'], 2)
        self.assertEqual(r.data['novos'], 1)
        self.assertEqual(r.data['por_perfil'], {'agencia': 1, 'viajante': 1})


class CorsDoSiteTest(TestCase):
    """A origem do site só abre as portas públicas — nunca a API logada."""
    SITE = 'https://uneworld.com.br'

    def _preflight(self, caminho, origem):
        return self.client.options(caminho, HTTP_ORIGIN=origem,
                                   HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST')

    def test_site_passa_nas_portas_publicas(self):
        for caminho in (CAPTURAR, '/api/curriculos/enviar/'):
            r = self._preflight(caminho, self.SITE)
            self.assertEqual(r.headers.get('Access-Control-Allow-Origin'), self.SITE, caminho)

    def test_site_nao_passa_no_resto_da_api(self):
        for caminho in ('/api/leads/', '/api/passengers/', '/api/users/'):
            r = self._preflight(caminho, self.SITE)
            self.assertIsNone(r.headers.get('Access-Control-Allow-Origin'), caminho)

    def test_origem_estranha_nao_passa_nem_na_porta_publica(self):
        r = self._preflight(CAPTURAR, 'https://mal.example')
        self.assertIsNone(r.headers.get('Access-Control-Allow-Origin'))
