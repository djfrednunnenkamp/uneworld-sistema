"""SÓ O GUIA DA VIAGEM ABRE O MATERIAL DA VIAGEM — a verificação de segurança.

Pedido do Fred (26/09/2026), com estas palavras: *"mesmo se eu não exigir
senha, é obrigatório a pessoa preencher o CPF e a data de nascimento dela. E
isso tem que bater com o cadastro lá que tem dela"*.

O combo pré-viagem é a pasta mais pesada que sai do sistema: passaporte, visto
e aéreo de quarenta pessoas num endereço sem login. O endereço viaja no
WhatsApp e é encaminhado por engano; a senha, quando existe, viaja na mesma
conversa. Por isso a porta passou a pedir algo que a pessoa É, conferido
contra o cadastro do guia daquela viagem.

Cada teste aqui é uma tentativa de passar sem ter o direito. O que se cobra é
a porta fechada — e, do outro lado, que o guia de verdade entre.
"""
import tempfile
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from passengers.models import Passenger
from trips.models import PassengerList, ListEnrollment, CrewRole
from .models import DriveNode, DrivePublicLink

MEDIA_TMP = tempfile.mkdtemp(prefix='uneworld-test-porta-')

# A porta é limitada a 10 tentativas por minuto por IP — a trava contra quem
# fica adivinhando, e ela tem o seu próprio teste. Aqui ela atrapalharia: um
# teste que faz oito tentativas erradas de propósito derrubaria o seguinte com
# 429, e o que se estaria medindo deixaria de ser a porta. O contador mora no
# cache, então limpá-lo entre os testes basta.

CPF_DO_GUIA = '529.982.247-25'
NASCIMENTO_DO_GUIA = date(1985, 3, 14)


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class PortaDoGuiaTest(TestCase):

    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.dono = User.objects.create_user('zzoperador', 'op@x.com', 'x')

        self.lista = PassengerList.objects.create(name='Itália em Outubro',
                                                  end_date=date.today() + timedelta(days=10))
        self.guia = Passenger.objects.create(full_name='Marina Alves', is_guide=True,
                                             cpf=CPF_DO_GUIA, birth_date=NASCIMENTO_DO_GUIA)
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.guia)
        # Um passageiro comum, com cadastro completo: ele NÃO é guia, e é a
        # tentativa mais provável de entrada indevida — alguém do grupo que
        # recebeu o link do guia por engano.
        self.passageiro = Passenger.objects.create(full_name='Joana Dias', cpf='168.995.350-09',
                                                   birth_date=date(1990, 7, 2))
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=self.passageiro)

        self.pasta = DriveNode.objects.create(owner=self.dono, kind='folder',
                                              name='Combo pré-viagem — Itália em Outubro')
        self.arquivo = DriveNode.objects.create(owner=self.dono, parent=self.pasta, kind='file',
                                                name='passaportes.pdf', original_name='passaportes.pdf',
                                                mime_type='application/pdf', file_size=5)
        self.arquivo.file.save('passaportes.pdf', ContentFile(b'%PDF-1.4 teste'), save=True)
        self.link = DrivePublicLink.objects.create(node=self.pasta, created_by=self.dono,
                                                   lista_do_guia=self.lista)
        self.fora = APIClient()          # quem tem o endereço e mais nada

    def url(self, o=''):
        return f'/api/drive/p/{self.link.token}/{o}'

    def entrar(self, **dados):
        return self.fora.post(self.url('entrar/'), dados, format='json')

    # ── a porta fechada ─────────────────────────────────────────────────────
    def test_sem_se_identificar_a_pagina_nao_conta_NADA(self):
        r = self.fora.get(self.url('info/'))
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.data['precisa_identificacao'], True)
        self.assertEqual(r.data['precisa_senha'], False, 'este link não tem senha — e mesmo assim tem porta')
        corpo = str(r.content)
        self.assertNotIn('Itália', corpo, 'nem de que viagem é')
        self.assertNotIn('passaportes', corpo, 'nem a relação de arquivos')
        self.assertNotIn('MARINA', corpo, 'nem o nome de quem poderia entrar')

    def test_sem_se_identificar_o_arquivo_nao_sai(self):
        self.assertEqual(self.fora.get(self.url(f'?item={self.arquivo.id}')).status_code, 401)
        self.assertEqual(self.fora.get(self.url('zip/')).status_code, 401)

    def test_o_passageiro_do_grupo_NAO_entra_com_os_dados_dele(self):
        """O caso mais provável de entrada indevida: alguém do próprio grupo
        que recebeu o link do guia por engano. Estar na viagem não basta."""
        r = self.entrar(cpf=self.passageiro.cpf, nascimento='1990-07-02')
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 401)

    def test_o_CPF_certo_com_a_data_errada_nao_entra(self):
        r = self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-15')
        self.assertEqual(r.status_code, 401)

    def test_a_data_certa_com_o_CPF_errado_nao_entra(self):
        r = self.entrar(cpf='111.444.777-35', nascimento='1985-03-14')
        self.assertEqual(r.status_code, 401)

    def test_a_resposta_NAO_diz_qual_dos_dois_errou(self):
        """"O CPF está certo, erre só a data" é meio caminho andado."""
        so_o_cpf = self.entrar(cpf=CPF_DO_GUIA, nascimento='1999-01-01')
        so_a_data = self.entrar(cpf='111.444.777-35', nascimento='1985-03-14')
        nenhum = self.entrar(cpf='111.444.777-35', nascimento='1999-01-01')
        self.assertEqual(so_o_cpf.data, so_a_data.data)
        self.assertEqual(so_o_cpf.data, nenhum.data)

    def test_mandar_os_campos_vazios_nao_abre_nada(self):
        """O perigo silencioso: um cadastro incompleto casaria com um pedido
        vazio se a comparação fosse ingênua."""
        for tentativa in ({}, {'cpf': '', 'nascimento': ''}, {'cpf': None, 'nascimento': None}):
            self.assertEqual(self.entrar(**tentativa).status_code, 401, tentativa)

    def test_um_guia_sem_CPF_no_cadastro_nao_vira_porta_aberta(self):
        """Comparar 'sem CPF' com 'sem CPF' não pode dar certo."""
        self.guia.cpf = ''
        self.guia.save()
        self.assertEqual(self.entrar(cpf='', nascimento='1985-03-14').status_code, 401)
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 401)

    def test_guia_de_OUTRA_lista_nao_abre_esta(self):
        outra = PassengerList.objects.create(name='Grécia em Maio')
        forasteiro = Passenger.objects.create(full_name='Caio Melo', is_guide=True,
                                              cpf='111.444.777-35', birth_date=date(1979, 5, 1))
        ListEnrollment.objects.create(passenger_list=outra, passenger=forasteiro)
        r = self.entrar(cpf='111.444.777-35', nascimento='1979-05-01')
        self.assertEqual(r.status_code, 401)

    def test_guia_que_CANCELOU_a_inscricao_perde_a_chave(self):
        ListEnrollment.objects.filter(passenger_list=self.lista, passenger=self.guia
                                      ).update(enrollment_status='cancelado')
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 401)

    def test_cookie_forjado_nao_abre(self):
        impostor = APIClient()
        impostor.cookies[f'up_{self.link.token[:10]}'] = self.link.token
        self.assertEqual(impostor.get(self.url('info/')).status_code, 401)

    def test_a_prova_de_um_link_nao_abre_o_link_vizinho(self):
        outra_pasta = DriveNode.objects.create(owner=self.dono, kind='folder', name='Outro combo')
        vizinho = DriveNode.objects.create(owner=self.dono, parent=outra_pasta, kind='file',
                                           name='b.pdf', original_name='b.pdf',
                                           mime_type='application/pdf', file_size=3)
        vizinho.file.save('b.pdf', ContentFile(b'%PDF'), save=True)
        outro = DrivePublicLink.objects.create(node=outra_pasta, created_by=self.dono,
                                               lista_do_guia=self.lista)
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 200)
        r = self.fora.get(f'/api/drive/p/{outro.token}/info/')
        self.assertEqual(r.status_code, 401, 'a prova é de um link só')

    def test_apertar_a_porta_derruba_quem_ja_estava_dentro(self):
        """Pôr senha num link que já tinha gente do lado de dentro tem de
        valer para essa gente também — senão apertar a segurança não aperta
        nada para quem importa."""
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 200)
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 200)
        self.link.definir_senha('agora-tem-senha')
        self.link.save()
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 401)

    def test_link_vencido_nao_abre_nem_para_o_guia(self):
        from django.utils import timezone
        self.link.expires_at = timezone.now() - timedelta(minutes=1)
        self.link.save()
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 404)

    def test_o_CPF_do_guia_nao_vaza_em_resposta_nenhuma(self):
        for r in (self.fora.get(self.url('info/')),
                  self.entrar(cpf='111.444.777-35', nascimento='1999-01-01'),
                  self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14')):
            self.assertNotIn('529', str(r.content), 'o CPF do guia nunca sai daqui')

    # ── a porta aberta, para o guia ─────────────────────────────────────────
    def test_o_guia_entra_e_o_material_abre(self):
        r = self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data['guia'], 'MARINA ALVES')
        info = self.fora.get(self.url('info/'))
        self.assertEqual(info.status_code, 200)
        self.assertEqual(len(info.data['itens']), 1)
        self.assertEqual(self.fora.get(self.url(f'?item={self.arquivo.id}')).status_code, 200)
        self.assertEqual(self.fora.get(self.url('zip/')).status_code, 200)

    def test_o_guia_digita_como_quiser_o_CPF_e_a_data(self):
        """No celular ninguém põe ponto no CPF, e o campo de data do navegador
        manda AAAA-MM-DD enquanto quem digita à mão escreve DD/MM/AAAA."""
        self.assertEqual(self.entrar(cpf='52998224725', nascimento='14/03/1985').status_code, 200)

    def test_quem_e_guia_SO_nesta_viagem_tambem_entra(self):
        """Guia se é de duas formas: no cadastro, ou pela função "Guia" desta
        viagem (Equipe Técnica) — quem guia sem ser guia de profissão."""
        self.guia.is_guide = False
        self.guia.save()
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 401)
        papel = CrewRole.objects.create(name='Guia')
        ListEnrollment.objects.get(passenger_list=self.lista, passenger=self.guia).crew_roles.add(papel)
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 200)

    def test_trocar_o_guia_da_viagem_troca_quem_abre(self):
        """A conferência é contra o cadastro VIVO: por isso o link guarda a
        lista, e não uma cópia dos CPFs no dia em que foi gerado."""
        novo = Passenger.objects.create(full_name='Caio Melo', is_guide=True,
                                        cpf='111.444.777-35', birth_date=date(1979, 5, 1))
        ListEnrollment.objects.create(passenger_list=self.lista, passenger=novo)
        self.assertEqual(APIClient().post(self.url('entrar/'),
                                          {'cpf': '111.444.777-35', 'nascimento': '1979-05-01'},
                                          format='json').status_code, 200)

    def test_quem_abre_avisa_o_que_falta_no_cadastro(self):
        """Descobrir que o guia não tem CPF na ficha no dia da viagem, com ele
        parado no aeroporto, é tarde demais."""
        from drive.identificacao import quem_pode_abrir
        self.assertEqual(quem_pode_abrir(self.lista),
                         [{'nome': 'MARINA ALVES', 'abre': True, 'falta': [],
                           'email': '', 'celular': ''}])
        self.guia.birth_date = None
        self.guia.save()
        self.assertEqual(quem_pode_abrir(self.lista),
                         [{'nome': 'MARINA ALVES', 'abre': False, 'falta': ['data de nascimento'],
                           'email': '', 'celular': ''}])

    def test_quem_abre_traz_por_onde_falar_com_o_guia(self):
        """A tela que gera o combo é a mesma que o manda: com o contato aqui,
        "mandar para o guia" é um clique em vez de copiar da ficha à mão — que
        é onde se erra uma letra e o material não chega."""
        from drive.identificacao import quem_pode_abrir
        self.guia.email = 'marina@exemplo.com.br'
        self.guia.mobile = '(48) 99999-1234'
        self.guia.save()
        guia = quem_pode_abrir(self.lista)[0]
        self.assertEqual(guia['email'], 'marina@exemplo.com.br')
        self.assertEqual(guia['celular'], '(48) 99999-1234')

    def test_guia_sem_contato_nao_inventa_nada(self):
        from drive.identificacao import quem_pode_abrir
        guia = quem_pode_abrir(self.lista)[0]
        self.assertEqual(guia['email'], '')
        self.assertEqual(guia['celular'], '', 'campo em branco é branco, e a tela decide o que fazer')

    def test_lista_sem_guia_nenhum_nao_abre_para_ninguem(self):
        """Fecha por falta, e não por sobra: sem guia definido, ninguém entra
        — e quem gera o combo vê isso na hora, pelo `quem_abre` vazio."""
        from drive.identificacao import quem_pode_abrir
        ListEnrollment.objects.filter(passenger_list=self.lista).delete()
        self.assertEqual(quem_pode_abrir(self.lista), [])
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 401)

    # ── as duas portas juntas ───────────────────────────────────────────────
    def test_com_senha_E_identificacao_as_duas_sao_cobradas(self):
        self.link.definir_senha('combinada-123')
        self.link.save()
        self.assertEqual(self.entrar(cpf=CPF_DO_GUIA, nascimento='1985-03-14').status_code, 401)
        self.assertEqual(self.entrar(senha='combinada-123').status_code, 401)
        self.assertEqual(self.entrar(senha='combinada-123', cpf=CPF_DO_GUIA,
                                     nascimento='1985-03-14').status_code, 200)
        self.assertEqual(self.fora.get(self.url('info/')).status_code, 200)

    def test_link_comum_do_drive_continua_sem_porta(self):
        """A porta é do material do guia. Uma foto mandada por WhatsApp não
        passa a pedir CPF de ninguém."""
        solto = DriveNode.objects.create(owner=self.dono, kind='file', name='foto.pdf',
                                         original_name='foto.pdf', mime_type='application/pdf',
                                         file_size=4)
        solto.file.save('foto.pdf', ContentFile(b'%PDF'), save=True)
        link = DrivePublicLink.objects.create(node=solto, created_by=self.dono)
        self.assertEqual(APIClient().get(f'/api/drive/p/{link.token}/').status_code, 200)


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class CombosAntigosGanhamAPortaTest(TestCase):
    """Os links que JÁ ESTÃO NA RUA também se fecham (migração `drive/0013`).

    Proteger só os combos novos seria proteger o que ainda não vazou e deixar
    aberto o que circula por e-mail e WhatsApp há mais tempo.
    """

    def setUp(self):
        User = get_user_model()
        self.dono = User.objects.create_user('zzantigo', 'a@x.com', 'x')
        self.lista = PassengerList.objects.create(name='Alpes Europeus')

    def _combo(self, nome):
        pasta = DriveNode.objects.create(owner=self.dono, kind='folder', name=nome)
        return DrivePublicLink.objects.create(node=pasta, created_by=self.dono)

    def _rodar_a_migracao(self):
        """Chama a função da migração com o registro de modelos de verdade.

        `import_module` porque o nome do módulo começa com número e não dá para
        escrever `from drive.migrations.0013... import`. Os modelos reais
        servem: a função só usa `apps.get_model`, e o que se está medindo é a
        REGRA de quem ganha a porta, não o histórico de esquema.
        """
        from importlib import import_module
        from django.apps import apps
        import_module('drive.migrations.0013_combos_antigos_ganham_a_porta').amarrar(apps, None)

    def test_o_combo_antigo_passa_a_pedir_identificacao(self):
        link = self._combo('Combo pré-viagem — Alpes Europeus')
        self.assertFalse(link.exige_identificacao, 'antes da migração ele abria para quem tivesse o endereço')
        self._rodar_a_migracao()
        link.refresh_from_db()
        self.assertEqual(link.lista_do_guia_id, self.lista.id)
        self.assertTrue(link.exige_identificacao)

    def test_pasta_renomeada_fica_como_esta_em_vez_de_trancar_a_viagem_errada(self):
        link = self._combo('Combo pré-viagem — Lista que não existe mais')
        self._rodar_a_migracao()
        link.refresh_from_db()
        self.assertIsNone(link.lista_do_guia_id)

    def test_link_comum_do_drive_nao_e_tocado(self):
        link = self._combo('Fotos do passeio')
        self._rodar_a_migracao()
        link.refresh_from_db()
        self.assertIsNone(link.lista_do_guia_id, 'a porta é do material do guia, não de toda pasta')

    def test_link_ja_DESLIGADO_nao_e_ressuscitado(self):
        from django.utils import timezone
        link = self._combo('Combo pré-viagem — Alpes Europeus')
        link.revoked_at = timezone.now()
        link.save()
        self._rodar_a_migracao()
        link.refresh_from_db()
        self.assertIsNone(link.lista_do_guia_id, 'link desligado não tem porta para ganhar')
