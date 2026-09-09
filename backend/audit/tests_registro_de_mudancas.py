"""O log responde: QUEM, O QUE e DE QUÊ PARA QUÊ — tabela por tabela.

A guarda de cobertura (`tests_cobertura_total`) diz que nenhuma tabela ficou de
fora da decisão. Este teste é o outro lado: prova que, para cada tabela que
entrou depois — e para as que mais doem (imagem, dinheiro, reserva) —, a linha
criada, alterada e apagada REALMENTE aparece no log, com o autor, a ação certa e
o valor antigo ao lado do novo. Sem isto, "estar na whitelist" seria só uma
promessa: já aconteceu de o modelo estar listado e o log sair vazio porque o
diff não via o campo.
"""
import base64

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase
from rest_framework.test import APITestCase

from audit.models import AuditLog

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')


def _mesmo(v):
    """Compara valor do log com valor do banco. Decimal('200') vira '200.00' no
    caminho — o que importa é o número, não a quantidade de zeros."""
    try:
        return f'{float(v):.4f}'
    except (TypeError, ValueError):
        return str(v)


def logs(model_name, action=None, **extra):
    qs = AuditLog.objects.filter(model_name=model_name, **extra)
    return qs.filter(action=action) if action else qs


class _Base(TestCase):
    """Fábricas mínimas — só o suficiente para a linha existir."""

    def roteiro(self, **kw):
        from itineraries.models import Itinerary
        return Itinerary.objects.create(name=kw.pop('name', 'Roteiro do log'), **kw)

    def agencia(self):
        from agencies.models import Agency
        return Agency.objects.create(name='Agência do log', person_type='juridica')

    def cidade(self):
        from config_api.models import ConfigCity, ConfigState, ConfigCountry
        pais = ConfigCountry.objects.create(name='Brasil', code='BR')
        estado = ConfigState.objects.create(country=pais, name='RS')
        return ConfigCity.objects.create(state=estado, name='Gramado')


class CicloDeVidaDasTabelasNovasTest(_Base):
    """criar → alterar → apagar, e as três coisas no log, para cada tabela que
    estava fora."""

    def _ciclo(self, obj, campo, novo, *, nome=None, acao_criar='create'):
        nome = nome or type(obj).__name__
        self.assertTrue(logs(nome, acao_criar).filter(object_id=str(obj.pk)).exists(),
                        f'{nome}: criar não foi logado')
        antigo = getattr(obj, campo)
        setattr(obj, campo, novo)
        obj.save()
        log = logs(nome, 'update').filter(object_id=str(obj.pk)).order_by('-id').first()
        self.assertIsNotNone(log, f'{nome}: alterar não foi logado')
        rotulo, mudanca = next(iter(log.changes.items()))
        # O rótulo é o nome que aparece na tela — nunca o nome da coluna.
        self.assertNotIn('_', rotulo, f'{nome}: o log mostrou o nome da coluna ({rotulo})')
        self.assertEqual(_mesmo(mudanca['antes']), _mesmo(antigo),
                         f'{nome}: o log não guardou o valor ANTIGO ({log.changes})')
        self.assertEqual(_mesmo(mudanca['depois']), _mesmo(novo),
                         f'{nome}: o log não guardou o valor NOVO ({log.changes})')
        pk = obj.pk
        obj.delete()
        self.assertTrue(logs(nome).filter(object_id=str(pk), action__in=('delete', 'purge')).exists(),
                        f'{nome}: apagar não foi logado')

    def test_contatos(self):
        from contacts.models import ContactDepartment, ContactPerson
        dep = ContactDepartment.objects.create(name='Vendas')
        self._ciclo(dep, 'name', 'Comercial')
        dep2 = ContactDepartment.objects.create(name='Suporte')
        pessoa = ContactPerson.objects.create(department=dep2, name='Ana', role='Atendimento')
        self._ciclo(pessoa, 'role', 'Coordenação')

    def test_ponto_do_mapa_e_onibus_do_roteiro(self):
        from itineraries.models import ItineraryMapPoint, ItineraryBus
        it = self.roteiro()
        ponto = ItineraryMapPoint.objects.create(itinerary=it, title='Coliseu', latitude=41.89, longitude=12.49)
        self._ciclo(ponto, 'title', 'Coliseu (noite)')
        onibus = ItineraryBus.objects.create(itinerary=it, name='Executivo 42')
        self._ciclo(onibus, 'name', 'Leito 30')

    def test_configuracao_do_calculo(self):
        from itineraries.models import ItineraryPricingConfig
        cfg = ItineraryPricingConfig.objects.create(itinerary=self.roteiro(), base_pax=20)
        self._ciclo(cfg, 'base_pax', 25)

    def test_pastas_e_documentos_do_roteiro(self):
        from itineraries.models import ItineraryDocument, ItineraryDocumentFolder
        it = self.roteiro()
        pasta = ItineraryDocumentFolder.objects.create(itinerary=it, name='Contratos')
        self._ciclo(pasta, 'name', 'Contratos assinados')
        doc = ItineraryDocument.objects.create(itinerary=it, name='Checklist', url='https://x.test/a')
        self._ciclo(doc, 'name', 'Checklist final')

    def test_paleta_de_cores(self):
        from laminas.models import UserColorPalette
        u = User.objects.create_user('paleta', 'p@x.com', 'Sx7!kdue92Lm')
        pal = UserColorPalette.objects.create(user=u, name='Verão', colors=['#fff'])
        self._ciclo(pal, 'name', 'Inverno')

    def test_conteudo_do_site(self):
        from sitecontent.models import SiteContent, HomeContent, HomeDestinationCard
        self._ciclo(SiteContent.objects.create(footer_email='a@x.com'), 'footer_email', 'b@x.com')
        self._ciclo(HomeContent.objects.create(hero_title='Viaje'), 'hero_title', 'Viaje com a gente')
        card = HomeDestinationCard.objects.create(destino_slug='europa', title='Europa')
        self._ciclo(card, 'title', 'Europa clássica')

    def test_treinamento(self):
        from trainings.models import Training
        t = Training.objects.create(title='Vendas 101')
        self._ciclo(t, 'title', 'Vendas 102')

    def test_reserva_e_quarto(self):
        from reservations.models import Reservation, ReservationRoom
        r = Reservation.objects.create(itinerary=self.roteiro(), agency=self.agencia(), pax=2)
        quarto = ReservationRoom.objects.create(reservation=r, label='Duplo', capacity=2, quantity=1)
        self._ciclo(quarto, 'label', 'Triplo')
        self._ciclo(r, 'pax', 4)

    def test_opcional_e_recebimento_do_contrato(self):
        from contracts.models import Contract, ContractInstallment, ContractInstallmentPayment, ContractOptional
        from decimal import Decimal
        c = Contract.objects.create(agency=self.agencia(), status='ativo', total_brl=Decimal('1000'))
        op = ContractOptional.objects.create(contract=c, name='Passeio de barco', unit_value_usd=Decimal('50'))
        self._ciclo(op, 'name', 'Passeio de barco (meio dia)')
        parcela = ContractInstallment.objects.create(contract=c, installment_number=1, value_brl=Decimal('500'))
        from django.utils import timezone
        pg = ContractInstallmentPayment.objects.create(installment=parcela, value_brl=Decimal('200'),
                                                       paid_at=timezone.now().date())
        self._ciclo(pg, 'value_brl', Decimal('250'))


class ImagemNoLogTest(_Base):
    """Imagem é o caso em que o log precisa dizer mais que "mudou": qual arquivo,
    de que tamanho, e que ele já não está mais lá quando for apagado."""

    def test_upload_de_imagem_do_roteiro_vira_upload_com_a_ficha_do_arquivo(self):
        from itineraries.models import ItineraryImage
        im = ItineraryImage(itinerary=self.roteiro(), kind='gallery', caption='Coliseu')
        im.image.save('coliseu.png', ContentFile(PNG), save=True)

        log = logs('ItineraryImage', 'upload').filter(object_id=str(im.pk)).first()
        self.assertIsNotNone(log, 'enviar imagem não foi logado como upload')
        ficha = log.changes.get('_file')
        self.assertIsNotNone(ficha, 'o log da imagem não guardou a ficha do arquivo')
        # O arquivo é guardado com nome sorteado (segurança), então o que a ficha
        # precisa dizer é o tipo e o tamanho — é o que identifica o arquivo depois.
        self.assertTrue(str(ficha.get('name', '')).endswith('.png'), ficha)
        self.assertGreater(ficha.get('size') or 0, 0, ficha)

    def test_trocar_a_legenda_da_imagem_mostra_de_para(self):
        from itineraries.models import ItineraryImage
        im = ItineraryImage(itinerary=self.roteiro(), kind='gallery', caption='Coliseu')
        im.image.save('coliseu.png', ContentFile(PNG), save=True)
        im.caption = 'Coliseu ao entardecer'
        im.save()
        log = logs('ItineraryImage', 'update').filter(object_id=str(im.pk)).order_by('-id').first()
        self.assertIsNotNone(log, 'editar a legenda não foi logado')
        self.assertEqual(log.changes.get('Legenda'), {'antes': 'Coliseu', 'depois': 'Coliseu ao entardecer'})

    def test_apagar_a_imagem_guarda_a_ficha_do_arquivo_que_se_foi(self):
        from itineraries.models import ItineraryImage
        im = ItineraryImage(itinerary=self.roteiro(), kind='gallery')
        im.image.save('sumiu.png', ContentFile(PNG), save=True)
        pk = im.pk
        im.delete()
        log = logs('ItineraryImage').filter(object_id=str(pk), action__in=('delete', 'purge')).first()
        self.assertIsNotNone(log, 'apagar imagem não foi logado')
        self.assertIn('_file', log.changes, 'o log da exclusão não guardou a ficha do arquivo')


class QuemFezTest(APITestCase):
    """O log tem que dizer QUEM — pelo nome, não pelo id — e de onde."""

    def setUp(self):
        from users_api.models import UserPermissions
        self.user = User.objects.create_user('ana', 'ana@x.com', 'Sx7!kdue92Lm',
                                             first_name='Ana', last_name='Souza')
        self.user.is_superuser = self.user.is_staff = True
        self.user.save()
        UserPermissions.objects.get_or_create(user=self.user)
        self.client.force_login(self.user)

    def test_criar_pela_api_grava_o_nome_de_quem_criou(self):
        r = self.client.post('/api/config/job-roles/', {'name': 'Gerência'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content[:200])
        log = AuditLog.objects.filter(model_name='ConfigJobRole', action='create').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.user_display, 'Ana Souza')
        self.assertEqual(log.user_id, self.user.pk)
        self.assertEqual(log.source, 'user')

    def test_mudanca_sem_usuario_fica_como_sistema(self):
        """Rotina automática também deixa rastro — assinada como Sistema, e não
        pendurada em quem passou por ali por último."""
        from config_api.models import ConfigJobRole
        ConfigJobRole.objects.create(name='Cargo automático')
        log = AuditLog.objects.filter(model_name='ConfigJobRole', action='create').first()
        self.assertEqual(log.user_display, 'Sistema')
        self.assertIsNone(log.user_id)


class LeituraDoQueMudouTest(_Base):
    """O log tem que ser LEGÍVEL: nome de campo em português e valor de verdade."""

    def test_o_retrato_da_linha_nao_traz_o_nome_da_coluna(self):
        from itineraries.models import Itinerary
        it = Itinerary.objects.create(name='Roteiro legível')
        log = logs('Itinerary', 'create').filter(object_id=str(it.pk)).first()
        self.assertIsNotNone(log)
        crus = [k for k in log.changes if '_' in k and not k.startswith('_')]
        self.assertEqual(crus, [], f'o log mostrou nomes de coluna: {crus}')

    def test_listas_do_registro_nao_viram_lixo_no_log(self):
        """As relações de lista (países, cidades, inclusos) escreviam o
        gerenciador da relação — "config_api.ConfigCity.None" — no lugar do
        conteúdo. Fora do retrato: quem registra lista faz isso de propósito
        (o serializer do roteiro compara país e cidade no diff dele)."""
        from itineraries.models import Itinerary
        it = Itinerary.objects.create(name='Roteiro sem lixo')
        log = logs('Itinerary', 'create').filter(object_id=str(it.pk)).first()
        lixo = [k for k, v in log.changes.items() if isinstance(v, str) and '.None' in v]
        self.assertEqual(lixo, [], f'campo com valor ilegível no log: {lixo}')
