"""TODA tabela do sistema tem um lado escolhido no Log — e ele é declarado aqui.

O Log do Sistema existe para responder três perguntas sobre qualquer mudança:
QUEM fez, O QUE mudou (criou, apagou, alterou) e DE QUÊ PARA QUÊ. Isso só vale
se nenhuma tabela ficar de fora em silêncio — e ficar de fora é o padrão: o
signal só olha o que está em `TRACKED_MODELS`, então um modelo novo nasce
invisível, sem erro nenhum, e ninguém descobre até precisar do histórico que
não existe.

Por isso a lista aqui embaixo é uma DECISÃO, não uma descrição:

  · `TRACKED_MODELS` (audit/tracking.py) — o signal loga sozinho cada linha.
  · `AUDITORIA_MANUAL` — a mudança é logada à mão na view, porque o evento é
    mais legível que o diff cru (upload, download, compartilhar, transferir) ou
    porque o signal sairia ilegível (um JSON inteiro como "antes/depois").
  · `SEM_AUDITORIA` — de propósito, com o motivo escrito.

Modelo novo em qualquer app do projeto quebra este teste até alguém escolher.
"""
from django.apps import apps
from django.db.models.signals import post_save, post_delete, pre_save
from django.test import TestCase

from audit.tracking import TRACKED_MODELS, log_save, log_delete, capture_pre_save
from audit.views import SCOPE_MODELS

APPS_DO_PROJETO = {
    'users_api', 'passengers', 'agencies', 'fornecedores', 'trips', 'dashboard',
    'config_api', 'audit', 'agenda', 'contracts', 'itineraries', 'contacts',
    'trainings', 'sitecontent', 'laminas', 'drive', 'vouchers', 'financeiro',
    'reservations', 'core', 'leads', 'curriculos',
}

# Logado à mão — {Modelo: onde}. O evento vale mais que o diff da linha.
AUDITORIA_MANUAL = {
    'DriveNode':                  'drive/views.py (upload, download, renomear, mover, compartilhar, transferir, lixeira)',
    'DriveNodeVersion':           'drive/views.py (cada versão salva do documento)',
    'DrivePublicLink':            'drive/views.py (criar/revogar link público)',
    'VoucherFlightConfirmation':  'vouchers/views.py (upload e exclusão do comprovante)',
    'FornecedorCartao':           'fornecedores/views.py (envio e remoção da foto do cartão de visita)',
    'VideoExport':                'itineraries/video_export.py (início/fim da exportação)',
    'TwoFactorConfig':            'users_api/views_2fa.py (ativar, desativar, resetar — sem o segredo)',
    'TwoFactorRecoveryCode':      'users_api/views_2fa.py (gerar novos códigos; o código em si nunca é logado)',
}

# Fora do log de propósito — {Modelo: por quê}.
SEM_AUDITORIA = {
    'AuditLog':            'é o próprio log: auditar o log é laço infinito',
    'AuditActorAvatar':    'cópia da foto do autor, criada pelo próprio log',
    'ItineraryDraft':      'rascunho automático por usuário: grava a cada poucos segundos e some ao salvar — logar seria afogar o log',
    'EmailLog':            'já é um registro de envio, com a sua própria tela',
    'CalendarPreference':  'preferência pessoal de exibição do calendário, não é dado do negócio',
    'DocumentUploadStaging': ('a foto esperando o formulário — some em minutos, e o que importa '
                              '(o documento que nasceu dela) é logado no envio'),
    'InviteToken':         'segredo de uso único; o convite enviado é logado como ação do usuário',
    'PasswordResetToken':  'segredo de uso único; o pedido de troca de senha é logado à parte',
    'ItineraryDay':        'entra no log do ROTEIRO (o serializer compara o dia-a-dia inteiro num diff só)',
    'ItineraryAccommodationLine': 'entra no log do ROTEIRO (campo "Valores das acomodações")',
    'VoucherDownload':     'marca que um voucher foi baixado; o download em si é logado como evento',
    'ComboPreViagem':      ('lembra qual pasta guarda o combo e o resumo dos dados de quando ele foi '
                            'montado; MONTAR o combo já é logado (vouchers/views.py) e é esse o evento'),
}


def _modelos_do_projeto():
    return [m for m in apps.get_models()
            if m._meta.app_label in APPS_DO_PROJETO and not m._meta.auto_created]


class CoberturaDoLogTest(TestCase):
    def test_toda_tabela_tem_um_lado_escolhido(self):
        conhecidos = set(TRACKED_MODELS) | set(AUDITORIA_MANUAL) | set(SEM_AUDITORIA)
        sem_decisao = sorted(m.__name__ for m in _modelos_do_projeto() if m.__name__ not in conhecidos)
        self.assertEqual(sem_decisao, [], 
            'Tabela nova sem lado no Log do Sistema. Escolha um: TRACKED_MODELS '
            '(audit/tracking.py), AUDITORIA_MANUAL ou SEM_AUDITORIA (com o motivo) '
            'em audit/tests_cobertura_total.py — ' + ', '.join(sem_decisao))

    def test_as_listas_nao_guardam_modelo_que_nao_existe_mais(self):
        """Rótulo de tabela que não existe mais é pior que inútil: dá a impressão
        de que aquilo é auditado. Foram assim `ConfigHighlight`, `ConfigKeyword` e
        `ConfigItineraryType`, apagados do sistema e ainda listados como
        rastreados."""
        existentes = {m.__name__ for m in apps.get_models()}
        orfaos = sorted((set(AUDITORIA_MANUAL) | set(SEM_AUDITORIA) | set(TRACKED_MODELS)) - existentes)
        self.assertEqual(orfaos, [], f'declaração sem tabela correspondente: {orfaos}')

    def test_nenhum_modelo_esta_nos_dois_lados(self):
        for nome in AUDITORIA_MANUAL:
            self.assertNotIn(nome, TRACKED_MODELS,
                             f'{nome} loga à mão E por signal: o log sairia em dobro')
        for nome in SEM_AUDITORIA:
            self.assertNotIn(nome, TRACKED_MODELS, f'{nome} está em SEM_AUDITORIA e rastreado')

    def test_todo_modelo_rastreado_tem_os_sinais_ligados(self):
        """Estar na lista não basta: o sinal precisa estar conectado ÀQUELE model
        (o registro é por sender). Sem isto, a linha entra na whitelist e mesmo
        assim nada é gravado."""
        por_nome = {}
        for m in apps.get_models():
            por_nome.setdefault(m.__name__, []).append(m)
        faltando = []
        for nome in TRACKED_MODELS:
            for model in por_nome.get(nome, []):
                for sinal, funcao, rotulo in ((post_save, log_save, 'post_save'),
                                              (post_delete, log_delete, 'post_delete'),
                                              (pre_save, capture_pre_save, 'pre_save')):
                    # `_live_receivers` devolve (síncronos, assíncronos) nas
                    # versões novas do Django e uma lista simples nas antigas.
                    vivos = sinal._live_receivers(model)
                    if isinstance(vivos, tuple):
                        vivos = [f for grupo in vivos for f in grupo]
                    if funcao not in vivos:
                        faltando.append(f'{nome}: {rotulo}')
        self.assertEqual(faltando, [], f'sinais desconectados: {faltando}')

    def test_todo_modelo_rastreado_aparece_em_alguma_area_do_log(self):
        """O log só serve se der para ACHAR. Cada modelo rastreado precisa cair
        em alguma área do botão "Log" (audit/views.py::SCOPE_MODELS) — senão ele
        é gravado e nunca aparece para quem procura pela área."""
        em_area = {nome for lista in SCOPE_MODELS.values() for nome in lista}
        # A busca geral (sem escopo) mostra tudo; estes são vistos por lá.
        SO_NA_BUSCA_GERAL = {
            'UserPermissions', 'AgencyMember', 'Fornecedor', 'Supplier', 'Trip',
            # As linhas do fornecedor (pessoas e contas de pagamento) seguem a
            # ficha dele: quem procura vai pela busca geral, como no próprio
            # 'Fornecedor' logo acima.
            'FornecedorContato', 'FornecedorConta',
            'CustomDocType', 'CustomDocField', 'ListAdditional', 'ContractClause',
            'ItineraryFieldTemplate', 'ContactDepartment', 'ContactPerson',
            'UserColorPalette', 'DocumentRequest', 'Training', 'SiteContent',
            'HomeContent', 'HomeDestinationCard', 'Reservation', 'ReservationRoom',
            'ContractInstallmentPayment', 'ContractOptional', 'ItineraryBus',
            'ItineraryMapPoint', 'ItineraryPricingConfig', 'ItineraryDocumentFolder',
        }
        fora = sorted(set(TRACKED_MODELS) - em_area - SO_NA_BUSCA_GERAL
                      - set(SCOPE_MODELS['settings']))
        self.assertEqual(fora, [], f'rastreado mas sem área no Log: {fora}')
