import uuid
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta

from core.storages import public_media_storage


def avatar_upload_path(instance, filename):
    # Sempre .webp: todo upload passa pelo pipeline central (core.images), que
    # revalida o conteúdo e re-encoda em WebP. Arquivos antigos (.jpg) seguem
    # servidos normalmente — a padronização vale para os novos.
    return f'avatars/{instance.user_id}/{uuid.uuid4().hex}.webp'


class PasswordResetToken(models.Model):
    user       = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reset_tokens')
    token      = models.UUIDField(default=uuid.uuid4, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used       = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(hours=2)
        super().save(*args, **kwargs)

    @property
    def is_valid(self):
        return not self.used and timezone.now() < self.expires_at


class UserPermissions(models.Model):
    user       = models.OneToOneField(User, on_delete=models.CASCADE, related_name='permissions')
    updated_at = models.DateTimeField(auto_now=True)

    # Perfil de permissão vinculado (link VIVO): quando o usuário é criado/atualizado
    # com um perfil, ele fica "amarrado" a ele. Editar o perfil nas Configurações
    # re-aplica as permissões a todos os vinculados (ver PermissionProfileViewSet).
    # Toggle manual de permissão desvincula (vira personalizado). SET_NULL para não
    # perder o usuário se o perfil for excluído.
    profile    = models.ForeignKey(
        'config_api.PermissionProfile', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='linked_permissions',
        verbose_name='Perfil de permissão vinculado',
    )

    # Dados de perfil
    phone      = models.CharField(max_length=30, blank=True, default='')
    # Data de aniversário da pessoa. Fica ao lado do CPF no cadastro: os dois são
    # dado pessoal de quem é o usuário, não configuração de acesso.
    birth_date = models.DateField('Data de aniversário', null=True, blank=True)
    # Marca se o usuário é VENDEDOR (aparece como tag na lista e pode ser usado
    # como vendedor de contratos). Definido por quem gerencia usuários.
    is_seller  = models.BooleanField('Vendedor', default=False)
    is_promoter = models.BooleanField('Promotor(a)', default=False)
    # Comissão do vendedor em % (aplicável quando is_seller). Null = sem comissão definida.
    seller_commission_percent = models.DecimalField('Comissão do vendedor (%)', max_digits=6, decimal_places=2, null=True, blank=True)
    # Cargo/função na operadora (CEO, Gerência, Vendas…) — catálogo em Configurações › Cargos.
    job_role = models.ForeignKey('config_api.ConfigJobRole', on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name='users', verbose_name='Cargo')
    # Os ESTADOS desta pessoa, quando o cargo dela é por região (ConfigJobRole.
    # por_regiao). Lista de siglas — ['RS', 'SC'] —, sempre na ordem oficial
    # (core/estados.py). Vazia para os cargos que não são por região, e limpa
    # sozinha quando o cargo muda para um que não é.
    job_role_states = models.JSONField('Estados do cargo', default=list, blank=True)

    # GRUPO (time) da pessoa — "Time de FIT", "Comercial", "Cruzeiros". Catálogo
    # em Configurações › Grupos. É o que separa as pessoas na página pública de
    # contato do site, e o motivo de a tela paralela de Contatos poder sair:
    # ver o docstring de `config_api.ConfigTeam`.
    team = models.ForeignKey('config_api.ConfigTeam', on_delete=models.SET_NULL,
                             null=True, blank=True, related_name='users', verbose_name='Grupo')

    # Exibir esta pessoa na página pública "equipe" do site (flag; o resto vem depois).
    show_on_site = models.BooleanField('Mostrar no site', default=False)
    # O QUE, dentro dela, o site mostra (pedido do Fred, 30/09/2026: "quando eu
    # ligo 'aparecer no site', um dropdown do lado com três opções"). Nascem
    # TODOS LIGADOS: quem acabou de mandar a pessoa para a página quer a ficha
    # dela inteira; desligar é a exceção, e por isso é a pessoa que desmarca.
    # `db_default` porque a coluna nasce NOT NULL e o servidor antigo continua
    # inserindo linhas enquanto a migração sobe (ver a lição do upload de lâmina).
    site_show_phone = models.BooleanField('Mostrar o telefone no site', default=True, db_default=True)
    site_show_email = models.BooleanField('Mostrar o e-mail no site', default=True, db_default=True)
    site_show_photo = models.BooleanField('Mostrar a foto no site', default=True, db_default=True)
    # Foto de perfil. Sempre revalidada e re-encodada como JPEG no upload (seguro).
    # `avatar` = recorte exibido; `avatar_original` = imagem completa enviada;
    # `avatar_crop` = enquadramento (u,v,du,dv,fw,fh) → dá para reabrir e desfazer.
    avatar          = models.ImageField('Foto de perfil', upload_to=avatar_upload_path, storage=public_media_storage, null=True, blank=True)
    avatar_original = models.ImageField('Foto de perfil (original)', upload_to=avatar_upload_path, storage=public_media_storage, null=True, blank=True)
    avatar_crop     = models.JSONField('Recorte da foto', default=dict, blank=True)
    # Travas de edição do PRÓPRIO usuário (definidas pelo admin). Ligadas, o usuário
    # não pode mudar a própria foto (lock_photo) / o próprio perfil (lock_profile).
    # O admin (com permissão) continua podendo alterar.
    lock_photo   = models.BooleanField('Travar foto do usuário', default=False)
    lock_profile = models.BooleanField('Travar perfil do usuário', default=False)
    # Segundo fator OBRIGATÓRIO para esta pessoa (decisão do admin). Ligado, ela
    # entra mas não usa o sistema enquanto não configurar o aplicativo
    # autenticador — a trava é aplicada no BACK (core.middleware), não só na tela.
    # Fica aqui, e não em TwoFactorConfig, porque é uma exigência sobre a conta:
    # vale mesmo para quem nunca abriu a configuração do 2FA.
    require_two_factor = models.BooleanField('Exigir autenticação de dois fatores', default=False)
    # QUANDO a exigência foi ligada. Serve para não derrubar quem está com a
    # conta aberta no meio do trabalho: a sessão que já existia antes disto
    # continua valendo (a pessoa só é AVISADA), e a trava passa a valer no
    # próximo login. Sem esta marca não dá para diferenciar as duas situações.
    require_two_factor_since = models.DateTimeField('Exigido desde', null=True, blank=True)

    # Visão Geral (Dashboard)
    dashboard_view_passengers  = models.BooleanField(default=False)
    dashboard_view_lists       = models.BooleanField(default=False)
    dashboard_view_enrollments = models.BooleanField(default=False)
    dashboard_view_birthdays   = models.BooleanField(default=False)

    # Passageiros
    passengers_view_basic    = models.BooleanField(default=False)
    passengers_view_full     = models.BooleanField(default=False)
    passengers_edit          = models.BooleanField(default=False)
    passengers_delete        = models.BooleanField(default=False)
    passengers_download_docs = models.BooleanField(default=False)
    passengers_upload_docs   = models.BooleanField(default=False)
    passengers_view_logs     = models.BooleanField(default=False)
    passengers_import        = models.BooleanField(default=False)
    passengers_export        = models.BooleanField(default=False)

    # Listas de Passageiros
    lists_view       = models.BooleanField(default=False)
    lists_edit       = models.BooleanField(default=False)
    lists_delete     = models.BooleanField(default=False)
    lists_view_logs  = models.BooleanField(default=False)
    lists_download   = models.BooleanField(default=False)

    # Vouchers (documento por passageiro/casal de uma lista) — "ver" é a base.
    voucher_view     = models.BooleanField(default=False)   # ver a aba e baixar os PDFs
    voucher_edit     = models.BooleanField(default=False)   # editar o layout (template global e por lista)
    voucher_publish  = models.BooleanField(default=False)   # publicar / voltar para edição
    voucher_agency   = models.BooleanField(default=False)   # dedicada a agências: vê só vouchers publicados e só os passageiros da própria agência
    voucher_agency_past = models.BooleanField(default=False)  # agência também vê vouchers de viagens em andamento/realizadas (2ª aba); sem isto, só as futuras
    voucher_flight   = models.BooleanField(default=False)   # enviar/trocar/remover a confirmação de voo (captura de tela) por passageiro
    voucher_labels   = models.BooleanField(default=False)   # gerar/imprimir as etiquetas dos passageiros (folha adesiva Pimaco)
    # Combo pré-viagem: monta a pasta da viagem (impressos + arquivos do grupo)
    # e o link que vai para o guia.
    voucher_combo    = models.BooleanField(default=False, db_default=False)
    voucher_past     = models.BooleanField(default=False)   # interno: ver a 2ª aba (viagens em andamento/realizadas); sem isto, só as futuras

    # Passageiros na Lista
    lists_passengers_add    = models.BooleanField(default=False)
    lists_passengers_edit   = models.BooleanField(default=False)
    lists_passengers_remove = models.BooleanField(default=False)

    # Agências
    agencies_view      = models.BooleanField(default=False)
    agencies_edit      = models.BooleanField(default=False)
    agencies_delete    = models.BooleanField(default=False)
    agencies_import    = models.BooleanField(default=False)
    agencies_export    = models.BooleanField(default=False)
    agencies_view_logs = models.BooleanField(default=False)

    # Fornecedores
    fornecedores_view      = models.BooleanField(default=False)
    fornecedores_create    = models.BooleanField(default=False)
    fornecedores_edit      = models.BooleanField(default=False)
    fornecedores_status    = models.BooleanField(default=False)   # ativar/inativar
    fornecedores_delete    = models.BooleanField(default=False)
    fornecedores_import    = models.BooleanField(default=False)
    fornecedores_export    = models.BooleanField(default=False)
    fornecedores_view_logs = models.BooleanField(default=False)

    # Contratos
    contracts_view   = models.BooleanField(default=False)
    contracts_edit   = models.BooleanField(default=False)
    contracts_delete = models.BooleanField(default=False)
    contracts_view_logs = models.BooleanField(default=False)
    contracts_change_seller = models.BooleanField(default=False)
    contracts_edit_exchange_rate = models.BooleanField(default=False)
    contracts_custom_clauses = models.BooleanField(default=False)
    # Mexer no VALOR de um opcional dentro do contrato. O valor vem do roteiro
    # (Valores › Opcionais); quem não tem só escolhe QUEM leva.
    contracts_optionals_price = models.BooleanField(default=False)
    contracts_clauses_edit = models.BooleanField(default=False)   # editar/criar cláusulas no contrato (sem roteiro)
    contracts_review = models.BooleanField(default=False)         # revisar (aprovar/reprovar) contratos assinados — operadora
    contracts_invoice_view = models.BooleanField(default=False)   # ver as abas "A faturar" e "Faturado"
    contracts_invoice = models.BooleanField(default=False)        # faturar (mover A faturar → Faturado)
    contracts_book_occupied = models.BooleanField(default=False)  # reservar acomodação marcada como ocupada/oculta no roteiro
    contratos_sign = models.BooleanField(default=False)           # enviar contrato para assinatura (agência não tem)

    # Reservas
    reservas_view       = models.BooleanField(default=False)      # ver as reservas (da própria agência)
    reservas_create     = models.BooleanField(default=False)      # criar reserva
    reservas_create_agency = models.BooleanField(default=False)   # criar reserva EM NOME de uma agência (operadora)
    reservas_cancel     = models.BooleanField(default=False)      # cancelar reserva
    reservas_view_all   = models.BooleanField(default=False)      # ver as reservas de TODAS as agências (operadora)
    reservas_overbook   = models.BooleanField(default=False)      # reservar ACIMA da capacidade/vagas do tipo
    reservas_delete     = models.BooleanField(default=False)      # remover/excluir uma reserva
    reservas_over_reserved = models.BooleanField(default=False)   # contrato com mais pessoas que o reservado
    reservas_over_capacity = models.BooleanField(default=False)   # seguir ao atingir o limite total do roteiro
    reservas_view_availability = models.BooleanField(default=True) # ver as colunas de disponibilidade (Disponível/Reservas online/Pagamento imediato)

    # Comissões dos vendedores (análise de vendas a partir dos contratos)
    commissions_view = models.BooleanField(default=False)         # acessar o módulo (por padrão vê só as PRÓPRIAS vendas)
    commissions_view_all = models.BooleanField(default=False)     # ver as vendas de TODOS os vendedores (ranking/equipe)
    commissions_export = models.BooleanField(default=False)       # exportar o relatório de comissões
    panels_view = models.BooleanField(default=False)             # ver os Painéis de Visualização (cards/gráficos de vendas)
    panels_view_values = models.BooleanField(default=False)      # ver os VALORES em R$ nos painéis (sem isso, só percentual)

    # Financeiro (previsto): entradas de contratos + contas a pagar dos custos + fluxo de caixa
    financeiro_view        = models.BooleanField(default=False)  # acessar o módulo Financeiro (pré-requisito)
    financeiro_receivables = models.BooleanField(default=False)  # aba "Entradas previstas" (exige view)
    financeiro_payables    = models.BooleanField(default=False)  # aba "Contas a pagar" (custos internos; exige view)
    financeiro_cashflow    = models.BooleanField(default=False)  # aba "Fluxo de caixa" (exige view)
    financeiro_past        = models.BooleanField(default=False)  # ver datas passadas (vencidos/histórico); senão só de hoje em diante
    financeiro_settle      = models.BooleanField(default=False)  # dar BAIXA na parcela (marcar recebido/não recebido) — ver ≠ mexer no dinheiro

    # Roteiros — Ver a lista → Abrir (só leitura) → Editar → Criar
    roteiros_view      = models.BooleanField(default=False)   # ver a LISTA de roteiros
    roteiros_open      = models.BooleanField(default=False)   # abrir o roteiro (só leitura)
    roteiros_edit      = models.BooleanField(default=False)   # editar o roteiro
    roteiros_create    = models.BooleanField(default=False)   # criar novos roteiros
    roteiros_delete    = models.BooleanField(default=False)
    roteiros_view_logs = models.BooleanField(default=False)
    roteiros_publish        = models.BooleanField(default=False)   # publicar/despublicar no site
    roteiros_edit_published = models.BooleanField(default=False)   # editar roteiros já publicados
    # Documentos do roteiro (uploads da aba Observações)
    roteiros_docs_view      = models.BooleanField(default=False)   # ver TODOS os documentos
    roteiros_docs_view_own  = models.BooleanField(default=False)   # ver só os próprios
    roteiros_docs_create    = models.BooleanField(default=False)   # enviar/criar documentos
    roteiros_docs_edit      = models.BooleanField(default=False)   # editar documentos
    roteiros_docs_delete    = models.BooleanField(default=False)   # excluir TODOS os documentos
    roteiros_docs_delete_own = models.BooleanField(default=False)  # excluir só os próprios
    # Fonte das imagens no roteiro: pegar da galeria (banco) OU só upload próprio.
    roteiros_images_from_gallery = models.BooleanField(default=False)  # pode puxar imagens da galeria pros roteiros
    # Permissão restrita: SÓ editar/enviar as imagens das LÂMINAS do roteiro (nada mais).
    roteiros_laminas_edit = models.BooleanField(default=False)
    # Mesma ideia, para os VÍDEOS dos anexos do roteiro (kind='video'): SÓ eles, nada mais.
    roteiros_videos_edit = models.BooleanField(default=False)
    # Desmarcar cláusula PADRÃO (estrelinha) num roteiro — ver Itinerary.clauses_removed.
    roteiros_clausulas_padrao = models.BooleanField(default=False)
    # ── Os botões de IA do roteiro, um a um ──────────────────────────────────
    # Cada "Importar/Montar com IA" tem a sua chave: quem cuida do aéreo pode
    # ganhar a IA dos VOOS sem ganhar a do roteiro inteiro. São permissões de
    # FERRAMENTA — o que a importação grava passa pelas permissões de sempre
    # (editar o roteiro, criar navio no catálogo…), que continuam mandando.
    roteiros_ia_roteiro  = models.BooleanField(default=False)   # montar o roteiro inteiro
    roteiros_ia_diaadia  = models.BooleanField(default=False)   # dia a dia
    roteiros_ia_info     = models.BooleanField(default=False)   # informações do roteiro
    roteiros_ia_voos     = models.BooleanField(default=False)   # voos
    roteiros_ia_hoteis   = models.BooleanField(default=False)   # hotéis
    roteiros_ia_veiculos = models.BooleanField(default=False)   # navios e trens (mesma tela)
    roteiros_ia_pontos   = models.BooleanField(default=False)   # pontos do mapa
    roteiros_ia_slides   = models.BooleanField(default=False)   # prompt dos slides

    # ── As ações EM LOTE da lista de roteiros, uma a uma ─────────────────────
    # Mudar a visibilidade de dez roteiros de uma vez não é o mesmo poder que
    # trocar a bagagem deles: são permissões separadas de propósito, e sem a
    # chave o botão nem aparece na barra de seleção. O que cada gravação exige
    # (editar o roteiro, publicar…) continua sendo conferido normalmente.
    roteiros_lote_visibilidade  = models.BooleanField(default=False)   # visibilidade + agências
    roteiros_lote_selo          = models.BooleanField(default=False)   # selo de destaque da capa
    roteiros_lote_bagagem       = models.BooleanField(default=False)   # regra de bagagem
    roteiros_lote_reservas      = models.BooleanField(default=False)   # percentuais de reserva
    roteiros_lote_arredondamento = models.BooleanField(default=False)  # passo do arredondamento
    roteiros_lote_pagamentos    = models.BooleanField(default=False)   # formas de pagamento

    # Contatos (departamentos + pessoas da página pública /contato do site).
    contacts_view   = models.BooleanField(default=False)
    contacts_create = models.BooleanField(default=False)
    contacts_edit   = models.BooleanField(default=False)
    contacts_delete = models.BooleanField(default=False)

    # Treinamentos (vídeos/palestras exibidos na página pública /treinamentos-uneworld).
    trainings_view    = models.BooleanField(default=False)   # ver a lista de treinamentos
    trainings_create  = models.BooleanField(default=False)   # criar treinamentos
    trainings_edit    = models.BooleanField(default=False)   # editar treinamentos
    trainings_delete  = models.BooleanField(default=False)
    trainings_publish = models.BooleanField(default=False)   # publicar/despublicar no site

    # Leads (contatos deixados nos formulários do site público).
    leads_view   = models.BooleanField(default=False)   # ver a lista e os números
    leads_edit   = models.BooleanField(default=False)   # atender: mudar situação, assumir, anotar
    leads_delete = models.BooleanField(default=False)
    leads_export = models.BooleanField(default=False)   # exportar a lista

    # Currículos (o "Trabalhe conosco" do site). Separado dos leads de
    # propósito: quem tria candidato não é quem atende cliente, e o currículo
    # carrega dado pessoal que não precisa estar à vista do comercial.
    curriculos_view   = models.BooleanField(default=False)   # ver a lista e baixar o arquivo
    curriculos_edit   = models.BooleanField(default=False)   # triar: situação, responsável, anotações
    curriculos_delete = models.BooleanField(default=False)
    curriculos_export = models.BooleanField(default=False)

    # Conteúdo da home (textos e imagens da página inicial do site).
    home_content_view = models.BooleanField(default=False)
    home_content_edit = models.BooleanField(default=False)   # inclui publicar (dispara o rebuild do site)

    # Lâminas (gerador de cartazes de roteiros).
    laminas_view        = models.BooleanField(default=False)   # ver e fazer lâminas (base)
    laminas_agency_logo = models.BooleanField(default=False)   # fazer lâmina com a logo/dados das agências
    laminas_agency      = models.BooleanField(default=False)   # agências: fazer a própria lâmina (só os dados dela)

    # Meus Documentos (Drive pessoal) — "ver" é a base; as demais dependem dela.
    documentos_view       = models.BooleanField(default=False)   # ver a aba e navegar os próprios
    documentos_create     = models.BooleanField(default=False)   # criar documentos Office em branco
    documentos_upload     = models.BooleanField(default=False)   # enviar arquivos (Word/Excel/PowerPoint)
    documentos_upload_any = models.BooleanField(default=False)   # enviar arquivos NÃO-Office (imagem, PDF, zip…)
    documentos_edit       = models.BooleanField(default=False)   # editar/renomear/mover
    documentos_share      = models.BooleanField(default=False)   # compartilhar com pessoas
    documentos_receive    = models.BooleanField(default=False)   # receber compartilhamentos (ver "Compartilhados")
    documentos_delete     = models.BooleanField(default=False)   # excluir (mandar p/ lixeira)
    documentos_purge      = models.BooleanField(default=False)   # apagar definitivo da lixeira antes dos 30 dias
    # Gerar LINK EXTERNO de um arquivo (endereço que abre sem login, para fora da
    # operadora). Separada de documentos_share de propósito: compartilhar com um
    # colega e abrir o arquivo para a internet são decisões de tamanho diferente.
    documentos_public_link = models.BooleanField(default=False)

    # Documentos DA EMPRESA — o espaço comum, que todo mundo com acesso enxerga
    # por inteiro. "Ver" é a base; enviar e mexer no que é dos outros vêm dela.
    documentos_empresa_view     = models.BooleanField(default=False)   # ver a aba "Da empresa"
    documentos_empresa_upload   = models.BooleanField(default=False)   # criar pasta / enviar arquivo lá
    documentos_empresa_edit_any = models.BooleanField(default=False)   # mexer no que OUTRA pessoa colocou

    # Galeria
    gallery_view          = models.BooleanField(default=False)   # ACESSO à galeria (base); os tipos abaixo dizem O QUE vê
    gallery_view_images   = models.BooleanField(default=False)   # ver imagens
    gallery_view_videos   = models.BooleanField(default=False)   # ver vídeos
    gallery_view_laminas  = models.BooleanField(default=False)   # ver lâminas
    gallery_upload_images = models.BooleanField(default=False)   # enviar imagens
    gallery_upload_videos = models.BooleanField(default=False)   # enviar vídeos
    gallery_upload_laminas= models.BooleanField(default=False)   # enviar lâminas
    gallery_delete_images = models.BooleanField(default=False)   # excluir imagens
    gallery_delete_videos = models.BooleanField(default=False)   # excluir vídeos
    gallery_delete_laminas= models.BooleanField(default=False)   # excluir lâminas
    gallery_edit          = models.BooleanField(default=False)   # (legado) enviar/editar — vale para todos os tipos
    gallery_delete        = models.BooleanField(default=False)   # (legado) excluir — vale para todos os tipos

    # Administração
    manage_users     = models.BooleanField(default=False)
    manage_settings  = models.BooleanField(default=False)
    view_audit_log   = models.BooleanField(default=False)

    # Calendário
    calendar_view              = models.BooleanField(default=False)
    calendar_view_birthdays    = models.BooleanField(default=False)
    calendar_view_all_deadlines = models.BooleanField(default=False)

    # Guias
    guides_view = models.BooleanField(default=False)

    # Log de e-mails
    email_log_view       = models.BooleanField(default=False)
    email_log_preview    = models.BooleanField(default=False)
    email_resend_actions = models.BooleanField(default=False)

    # Usuários
    users_view               = models.BooleanField(default=False)
    users_edit               = models.BooleanField(default=False)
    users_block              = models.BooleanField(default=False)
    users_delete             = models.BooleanField(default=False)
    users_manage_permissions = models.BooleanField(default=False)
    users_set_password       = models.BooleanField(default=False)
    # Exportar a lista (PDF/CSV/texto). Separada de `users_view` de propósito:
    # ver na tela e LEVAR PARA FORA (CPF, aniversário, telefone num arquivo) são
    # coisas diferentes, e nem todo mundo que consulta precisa poder tirar cópia.
    users_export             = models.BooleanField(default=False)
    users_view_logs          = models.BooleanField(default=False)
    users_storage_view       = models.BooleanField(default=False)   # ver o uso de armazenamento (Meus Documentos) de um usuário
    users_storage_limit      = models.BooleanField(default=False)   # definir/limpar o limite de armazenamento de um usuário

    # ── Arquivos de OUTRA pessoa (Meus Documentos de um usuário) ──────────────
    # Entrar no Drive de alguém é ler documento privado: contrato, foto de
    # passaporte, o que a pessoa guardou achando que só ela veria. Por isso não
    # basta administrar usuários — é permissão PRÓPRIA, desligada por padrão, e
    # cada abertura fica no log. As três abaixo são degraus separados: ver não é
    # compartilhar, compartilhar não é excluir, e excluir UM não é varrer a
    # pasta inteira de uma vez.
    users_files_view         = models.BooleanField(default=False)   # abrir e baixar os arquivos de um usuário
    users_files_share        = models.BooleanField(default=False)   # compartilhar os arquivos de um usuário com outras pessoas
    users_files_delete       = models.BooleanField(default=False)   # excluir um arquivo de um usuário (vai p/ a lixeira dele)
    users_files_bulk_delete  = models.BooleanField(default=False)   # excluir VÁRIOS de uma vez (seleção em massa)

    # Limite de armazenamento do Drive (Meus Documentos), em bytes. null = ilimitado.
    storage_limit_bytes      = models.PositiveBigIntegerField('Limite de armazenamento (bytes)', null=True, blank=True)

    # Configurações — acesso global
    settings_view             = models.BooleanField(default=False)
    settings_csv_import       = models.BooleanField(default=False)
    settings_csv_export       = models.BooleanField(default=False)
    settings_view_logs        = models.BooleanField(default=False)

    # Configurações — legado (acesso completo à seção; mantido para compatibilidade)
    settings_professions      = models.BooleanField(default=False)
    settings_languages        = models.BooleanField(default=False)
    settings_countries        = models.BooleanField(default=False)
    settings_genders          = models.BooleanField(default=False)
    settings_vaccines         = models.BooleanField(default=False)
    settings_doc_types        = models.BooleanField(default=False)
    settings_prof_cards       = models.BooleanField(default=False)
    settings_user_profiles    = models.BooleanField(default=False)
    settings_list_additionals = models.BooleanField(default=False)
    settings_crew_roles       = models.BooleanField(default=False)
    settings_special_needs    = models.BooleanField(default=False)
    # Passo a passo do seguro (Configurações › Acionamento do seguro).
    settings_insurance        = models.BooleanField(default=False, db_default=False)
    settings_copy_presets     = models.BooleanField(default=False)

    # Configurações — granular por seção
    # Alergias (Configurações › Alergias). Seção nova: só granular, sem a
    # flag "legado" das antigas — e com `db_default` para o INSERT do servidor
    # com código antigo não quebrar durante o deploy.
    settings_allergies_view            = models.BooleanField(default=False, db_default=False)
    settings_allergies_edit            = models.BooleanField(default=False, db_default=False)
    settings_allergies_delete          = models.BooleanField(default=False, db_default=False)
    settings_allergies_bulk_delete     = models.BooleanField(default=False, db_default=False)
    settings_allergies_bulk_import     = models.BooleanField(default=False, db_default=False)
    settings_allergies_export          = models.BooleanField(default=False, db_default=False)
    settings_special_needs_view        = models.BooleanField(default=False)
    settings_special_needs_edit        = models.BooleanField(default=False)
    settings_special_needs_delete      = models.BooleanField(default=False)
    settings_special_needs_bulk_delete = models.BooleanField(default=False)
    settings_special_needs_bulk_import = models.BooleanField(default=False)
    settings_special_needs_export      = models.BooleanField(default=False)
    settings_insurance_view            = models.BooleanField(default=False, db_default=False)
    settings_insurance_edit            = models.BooleanField(default=False, db_default=False)
    settings_copy_presets_view         = models.BooleanField(default=False)
    settings_copy_presets_edit         = models.BooleanField(default=False)
    settings_copy_presets_delete       = models.BooleanField(default=False)
    settings_copy_presets_bulk_delete  = models.BooleanField(default=False)
    settings_copy_presets_bulk_import  = models.BooleanField(default=False)
    settings_copy_presets_export       = models.BooleanField(default=False)
    settings_professions_view        = models.BooleanField(default=False)
    settings_professions_edit        = models.BooleanField(default=False)
    settings_professions_delete      = models.BooleanField(default=False)
    settings_professions_bulk_delete = models.BooleanField(default=False)
    settings_professions_bulk_import = models.BooleanField(default=False)
    settings_professions_import_web  = models.BooleanField(default=False)
    settings_languages_view          = models.BooleanField(default=False)
    settings_languages_edit          = models.BooleanField(default=False)
    settings_languages_delete        = models.BooleanField(default=False)
    settings_languages_bulk_delete   = models.BooleanField(default=False)
    settings_languages_bulk_import   = models.BooleanField(default=False)
    settings_languages_import_web    = models.BooleanField(default=False)
    settings_countries_view          = models.BooleanField(default=False)
    settings_countries_edit          = models.BooleanField(default=False)
    settings_countries_delete        = models.BooleanField(default=False)
    settings_countries_bulk_delete   = models.BooleanField(default=False)
    settings_countries_bulk_import   = models.BooleanField(default=False)
    settings_countries_import_web    = models.BooleanField(default=False)
    settings_genders_view            = models.BooleanField(default=False)
    settings_genders_edit            = models.BooleanField(default=False)
    settings_genders_delete          = models.BooleanField(default=False)
    settings_genders_bulk_delete     = models.BooleanField(default=False)
    settings_genders_bulk_import     = models.BooleanField(default=False)
    settings_payment_methods_view    = models.BooleanField(default=False)
    settings_payment_methods_edit    = models.BooleanField(default=False)
    settings_payment_methods_delete  = models.BooleanField(default=False)
    settings_payment_methods_bulk_import = models.BooleanField(default=False)
    # Modelos de documentos (calibração de gabaritos de etiqueta/PDF)
    settings_doc_models_view    = models.BooleanField(default=False)
    settings_doc_models_edit    = models.BooleanField(default=False)   # editar/salvar rascunho
    settings_doc_models_publish = models.BooleanField(default=False)   # publicar (afeta PDFs reais)
    settings_exchange_rates_view     = models.BooleanField(default=False)
    settings_exchange_rates_edit     = models.BooleanField(default=False)
    settings_exchange_rates_delete   = models.BooleanField(default=False)
    settings_exchange_rates_bulk_import = models.BooleanField(default=False)
    # Câmbio: opções avançadas (auto-atualização / fonte externa) e arredondamento
    # são capacidades extras, controladas à parte do edit básico (taxa + acréscimo).
    settings_exchange_rates_advanced = models.BooleanField(default=False)
    settings_exchange_rates_rounding = models.BooleanField(default=False)
    # Forçar a atualização automática agora (botão "Atualizar câmbio agora").
    settings_exchange_rates_update_now = models.BooleanField(default=False)
    settings_vaccines_view           = models.BooleanField(default=False)
    settings_vaccines_edit           = models.BooleanField(default=False)
    settings_vaccines_delete         = models.BooleanField(default=False)
    settings_vaccines_bulk_delete    = models.BooleanField(default=False)
    settings_vaccines_bulk_import    = models.BooleanField(default=False)
    settings_vaccines_import_web     = models.BooleanField(default=False)
    settings_doc_types_view          = models.BooleanField(default=False)
    settings_doc_types_edit          = models.BooleanField(default=False)
    settings_doc_types_delete        = models.BooleanField(default=False)
    settings_doc_types_bulk_delete   = models.BooleanField(default=False)
    settings_doc_types_bulk_import   = models.BooleanField(default=False)
    settings_prof_cards_view         = models.BooleanField(default=False)
    settings_prof_cards_edit         = models.BooleanField(default=False)
    settings_prof_cards_delete       = models.BooleanField(default=False)
    settings_prof_cards_bulk_delete  = models.BooleanField(default=False)
    settings_prof_cards_bulk_import  = models.BooleanField(default=False)
    settings_prof_cards_import_web   = models.BooleanField(default=False)
    settings_user_profiles_view      = models.BooleanField(default=False)
    settings_user_profiles_edit      = models.BooleanField(default=False)
    settings_user_profiles_delete    = models.BooleanField(default=False)
    settings_user_profiles_bulk_import = models.BooleanField(default=False)
    settings_job_roles_view          = models.BooleanField(default=False)
    settings_job_roles_edit          = models.BooleanField(default=False)
    settings_job_roles_delete        = models.BooleanField(default=False)
    settings_teams_view              = models.BooleanField(default=False)
    settings_teams_edit              = models.BooleanField(default=False)
    settings_teams_delete            = models.BooleanField(default=False)
    settings_list_additionals_view         = models.BooleanField(default=False)
    settings_list_additionals_edit         = models.BooleanField(default=False)
    settings_list_additionals_delete       = models.BooleanField(default=False)
    settings_list_additionals_bulk_delete  = models.BooleanField(default=False)
    settings_list_additionals_bulk_import  = models.BooleanField(default=False)
    settings_crew_roles_view         = models.BooleanField(default=False)
    settings_crew_roles_edit         = models.BooleanField(default=False)
    settings_crew_roles_delete       = models.BooleanField(default=False)
    settings_crew_roles_bulk_delete  = models.BooleanField(default=False)
    settings_crew_roles_bulk_import  = models.BooleanField(default=False)
    settings_accommodations_view         = models.BooleanField(default=False)
    settings_accommodations_edit         = models.BooleanField(default=False)
    settings_accommodations_delete       = models.BooleanField(default=False)
    settings_accommodations_bulk_delete  = models.BooleanField(default=False)
    settings_accommodations_bulk_import  = models.BooleanField(default=False)
    settings_ship_cabins_view            = models.BooleanField(default=False)
    settings_ship_cabins_edit            = models.BooleanField(default=False)
    settings_ship_cabins_delete          = models.BooleanField(default=False)
    settings_ship_cabins_bulk_import     = models.BooleanField(default=False)
    settings_ship_cabins_export          = models.BooleanField(default=False)
    settings_airports_view           = models.BooleanField(default=False)
    settings_airports_edit           = models.BooleanField(default=False)
    settings_airports_delete         = models.BooleanField(default=False)
    settings_airports_bulk_delete    = models.BooleanField(default=False)
    settings_airports_bulk_import    = models.BooleanField(default=False)
    settings_airports_import_web     = models.BooleanField(default=False)
    settings_airlines_view           = models.BooleanField(default=False)
    settings_airlines_edit           = models.BooleanField(default=False)
    settings_airlines_delete         = models.BooleanField(default=False)
    settings_airlines_bulk_delete    = models.BooleanField(default=False)
    settings_airlines_bulk_import    = models.BooleanField(default=False)
    settings_airlines_import_web     = models.BooleanField(default=False)
    settings_bus_maps_view           = models.BooleanField(default=False)
    settings_bus_maps_edit           = models.BooleanField(default=False)
    settings_bus_maps_delete         = models.BooleanField(default=False)
    settings_bus_maps_bulk_import    = models.BooleanField(default=False)
    settings_contract_clauses_view   = models.BooleanField(default=False)
    settings_contract_clauses_edit   = models.BooleanField(default=False)
    settings_contract_clauses_delete = models.BooleanField(default=False)
    settings_contract_clauses_bulk_import = models.BooleanField(default=False)
    settings_terms_view              = models.BooleanField(default=False)
    settings_terms_edit              = models.BooleanField(default=False)
    settings_terms_bulk_import       = models.BooleanField(default=False)
    settings_operating_company_view  = models.BooleanField(default=False)
    settings_operating_company_edit  = models.BooleanField(default=False)
    settings_operating_company_bulk_import = models.BooleanField(default=False)
    settings_itinerary_categories_view        = models.BooleanField(default=False)
    settings_itinerary_categories_edit        = models.BooleanField(default=False)
    settings_itinerary_categories_delete      = models.BooleanField(default=False)
    settings_itinerary_categories_bulk_import = models.BooleanField(default=False)

    # Listas do Roteiro (Tipos de Roteiro · Companhias Marítimas · Moedas)
    settings_maritime_companies_view     = models.BooleanField(default=False)
    settings_maritime_companies_edit     = models.BooleanField(default=False)
    settings_maritime_companies_delete   = models.BooleanField(default=False)
    settings_currencies_view             = models.BooleanField(default=False)
    settings_currencies_edit             = models.BooleanField(default=False)
    settings_currencies_delete           = models.BooleanField(default=False)
    # Bancos e tipos de conta — as listas das contas bancárias da agência.
    # Prompts de IA — o texto que o sistema manda para a IA, editável.
    settings_ai_prompts_view             = models.BooleanField(default=False, db_default=False)
    settings_ai_prompts_edit             = models.BooleanField(default=False, db_default=False)
    settings_ai_prompts_delete           = models.BooleanField(default=False, db_default=False)
    settings_banks_view                  = models.BooleanField(default=False, db_default=False)
    settings_banks_edit                  = models.BooleanField(default=False, db_default=False)
    settings_banks_delete                = models.BooleanField(default=False, db_default=False)
    settings_bank_account_types_view     = models.BooleanField(default=False, db_default=False)
    settings_bank_account_types_edit     = models.BooleanField(default=False, db_default=False)
    settings_bank_account_types_delete   = models.BooleanField(default=False, db_default=False)
    settings_cost_categories_view        = models.BooleanField(default=False)
    settings_cost_categories_edit        = models.BooleanField(default=False)
    settings_cost_categories_delete      = models.BooleanField(default=False)
    settings_cost_categories_bulk_import = models.BooleanField(default=False)
    settings_cost_categories_export      = models.BooleanField(default=False)

    # Categorias de treinamento (Treinamentos › cadastro escolhe numa lista).
    # `db_default` porque coluna NOT NULL nova sem padrão NO BANCO derruba o
    # INSERT de um servidor que ainda roda o código antigo (regra da casa).
    settings_training_categories_view        = models.BooleanField(default=False, db_default=False)
    settings_training_categories_edit        = models.BooleanField(default=False, db_default=False)
    settings_training_categories_delete      = models.BooleanField(default=False, db_default=False)
    settings_training_categories_bulk_import = models.BooleanField(default=False, db_default=False)
    settings_training_categories_export      = models.BooleanField(default=False, db_default=False)

    # Palestrantes (Treinamentos › cadastro escolhe numa lista e pode criar ali).
    settings_speakers_view        = models.BooleanField(default=False, db_default=False)
    settings_speakers_edit        = models.BooleanField(default=False, db_default=False)
    settings_speakers_delete      = models.BooleanField(default=False, db_default=False)
    settings_speakers_bulk_import = models.BooleanField(default=False, db_default=False)
    settings_speakers_export      = models.BooleanField(default=False, db_default=False)
    settings_flight_segments_view        = models.BooleanField(default=False)
    settings_flight_segments_edit        = models.BooleanField(default=False)
    settings_flight_segments_delete      = models.BooleanField(default=False)
    settings_flight_classes_view         = models.BooleanField(default=False)
    settings_flight_classes_edit         = models.BooleanField(default=False)
    settings_flight_classes_delete       = models.BooleanField(default=False)
    settings_flight_classes_bulk_import  = models.BooleanField(default=False)
    settings_flight_classes_export       = models.BooleanField(default=False)
    settings_inclusions_view             = models.BooleanField(default=False)
    settings_inclusions_edit             = models.BooleanField(default=False)
    settings_inclusions_delete           = models.BooleanField(default=False)
    settings_inclusions_bulk_import      = models.BooleanField(default=False)
    settings_inclusions_export           = models.BooleanField(default=False)
    settings_special_dates_view          = models.BooleanField(default=False)
    settings_special_dates_edit          = models.BooleanField(default=False)
    settings_special_dates_delete        = models.BooleanField(default=False)
    settings_special_dates_bulk_import   = models.BooleanField(default=False)
    settings_special_dates_export        = models.BooleanField(default=False)
    settings_hotels_view                 = models.BooleanField(default=False)
    settings_hotels_edit                 = models.BooleanField(default=False)
    settings_hotels_delete               = models.BooleanField(default=False)
    settings_hotels_bulk_import          = models.BooleanField(default=False)
    settings_hotels_export               = models.BooleanField(default=False)
    settings_boats_view                  = models.BooleanField(default=False)
    settings_boats_edit                  = models.BooleanField(default=False)
    settings_boats_delete                = models.BooleanField(default=False)
    settings_boats_bulk_import           = models.BooleanField(default=False)
    settings_boats_export                = models.BooleanField(default=False)
    settings_terrestre_companies_view    = models.BooleanField(default=False)
    settings_terrestre_companies_edit    = models.BooleanField(default=False)
    settings_terrestre_companies_delete  = models.BooleanField(default=False)
    settings_terrestre_companies_bulk_import = models.BooleanField(default=False)
    settings_terrestre_companies_export  = models.BooleanField(default=False)
    # Conectores de IA (catálogo de IAs com logo/link usado pelos pop-ups "… com IA")
    settings_ai_connectors_view          = models.BooleanField(default=False)
    settings_ai_connectors_edit          = models.BooleanField(default=False)
    settings_ai_connectors_delete        = models.BooleanField(default=False)
    settings_ai_connectors_bulk_import   = models.BooleanField(default=False)
    settings_ai_connectors_export        = models.BooleanField(default=False)
    # ── Operadora: permissão por aba (ver/editar) ──
    settings_operating_company_dados_view        = models.BooleanField(default=False)
    settings_operating_company_dados_edit        = models.BooleanField(default=False)
    settings_operating_company_pix_view          = models.BooleanField(default=False)
    settings_operating_company_pix_edit          = models.BooleanField(default=False)
    settings_operating_company_assinatura_view   = models.BooleanField(default=False)
    settings_operating_company_assinatura_edit   = models.BooleanField(default=False)
    settings_operating_company_logos_view        = models.BooleanField(default=False)
    settings_operating_company_logos_edit        = models.BooleanField(default=False)
    settings_operating_company_cores_view        = models.BooleanField(default=False)
    settings_operating_company_cores_edit        = models.BooleanField(default=False)
    # ── Templates do Roteiro (permissão individual por template) ──
    settings_tpl_general_view          = models.BooleanField(default=False)
    settings_tpl_general_edit          = models.BooleanField(default=False)
    settings_tpl_general_delete        = models.BooleanField(default=False)
    settings_tpl_general_bulk_import   = models.BooleanField(default=False)
    settings_tpl_general_export        = models.BooleanField(default=False)
    settings_tpl_included_view         = models.BooleanField(default=False)
    settings_tpl_included_edit         = models.BooleanField(default=False)
    settings_tpl_included_delete       = models.BooleanField(default=False)
    settings_tpl_included_bulk_import  = models.BooleanField(default=False)
    settings_tpl_included_export       = models.BooleanField(default=False)
    settings_tpl_not_included_view     = models.BooleanField(default=False)
    settings_tpl_not_included_edit     = models.BooleanField(default=False)
    settings_tpl_not_included_delete   = models.BooleanField(default=False)
    settings_tpl_not_included_bulk_import = models.BooleanField(default=False)
    settings_tpl_not_included_export   = models.BooleanField(default=False)
    settings_tpl_optionals_view        = models.BooleanField(default=False)
    settings_tpl_optionals_edit        = models.BooleanField(default=False)
    settings_tpl_optionals_delete      = models.BooleanField(default=False)
    settings_tpl_optionals_bulk_import = models.BooleanField(default=False)
    settings_tpl_optionals_export      = models.BooleanField(default=False)
    settings_tpl_documents_view        = models.BooleanField(default=False)
    settings_tpl_documents_edit        = models.BooleanField(default=False)
    settings_tpl_documents_delete      = models.BooleanField(default=False)
    settings_tpl_documents_bulk_import = models.BooleanField(default=False)
    settings_tpl_documents_export      = models.BooleanField(default=False)
    settings_tpl_insurance_view        = models.BooleanField(default=False)
    settings_tpl_insurance_edit        = models.BooleanField(default=False)
    settings_tpl_insurance_delete      = models.BooleanField(default=False)
    settings_tpl_insurance_bulk_import = models.BooleanField(default=False)
    settings_tpl_insurance_export      = models.BooleanField(default=False)
    settings_tpl_extras_view           = models.BooleanField(default=False)
    settings_tpl_extras_edit           = models.BooleanField(default=False)
    settings_tpl_extras_delete         = models.BooleanField(default=False)
    settings_tpl_extras_bulk_import    = models.BooleanField(default=False)
    settings_tpl_extras_export         = models.BooleanField(default=False)
    settings_tpl_lamina_view           = models.BooleanField(default=False)
    settings_tpl_lamina_edit           = models.BooleanField(default=False)
    settings_tpl_lamina_delete         = models.BooleanField(default=False)
    settings_tpl_lamina_bulk_import    = models.BooleanField(default=False)
    settings_tpl_lamina_export         = models.BooleanField(default=False)
    settings_tpl_flights_view          = models.BooleanField(default=False)
    settings_tpl_flights_edit          = models.BooleanField(default=False)
    settings_tpl_flights_delete        = models.BooleanField(default=False)
    settings_tpl_flights_bulk_import   = models.BooleanField(default=False)
    settings_tpl_flights_export        = models.BooleanField(default=False)
    settings_tpl_hotels_view           = models.BooleanField(default=False)
    settings_tpl_hotels_edit           = models.BooleanField(default=False)
    settings_tpl_hotels_delete         = models.BooleanField(default=False)
    settings_tpl_hotels_bulk_import    = models.BooleanField(default=False)
    settings_tpl_hotels_export         = models.BooleanField(default=False)
    settings_tpl_accommodation_view    = models.BooleanField(default=False)
    settings_tpl_accommodation_edit    = models.BooleanField(default=False)
    settings_tpl_accommodation_delete  = models.BooleanField(default=False)
    settings_tpl_accommodation_bulk_import = models.BooleanField(default=False)
    settings_tpl_accommodation_export  = models.BooleanField(default=False)
    settings_tpl_terrestre_view        = models.BooleanField(default=False)
    settings_tpl_terrestre_edit        = models.BooleanField(default=False)
    settings_tpl_terrestre_delete      = models.BooleanField(default=False)
    settings_tpl_terrestre_bulk_import = models.BooleanField(default=False)
    settings_tpl_terrestre_export      = models.BooleanField(default=False)
    settings_tpl_boat_view             = models.BooleanField(default=False)
    settings_tpl_boat_edit             = models.BooleanField(default=False)
    settings_tpl_boat_delete           = models.BooleanField(default=False)
    settings_tpl_boat_bulk_import      = models.BooleanField(default=False)
    settings_tpl_boat_export           = models.BooleanField(default=False)
    settings_tpl_weather_view        = models.BooleanField(default=False)
    settings_tpl_weather_edit        = models.BooleanField(default=False)
    settings_tpl_weather_delete      = models.BooleanField(default=False)
    settings_tpl_weather_bulk_import = models.BooleanField(default=False)
    settings_tpl_weather_export      = models.BooleanField(default=False)
    settings_tpl_what_to_bring_view        = models.BooleanField(default=False)
    settings_tpl_what_to_bring_edit        = models.BooleanField(default=False)
    settings_tpl_what_to_bring_delete      = models.BooleanField(default=False)
    settings_tpl_what_to_bring_bulk_import = models.BooleanField(default=False)
    settings_tpl_what_to_bring_export      = models.BooleanField(default=False)

    # Exportar CSV (download) — granular por área. Antes o download dependia só
    # de "_view"; agora cada área tem permissão própria de download.
    settings_professions_export          = models.BooleanField(default=False)
    settings_languages_export            = models.BooleanField(default=False)
    settings_countries_export            = models.BooleanField(default=False)
    settings_genders_export              = models.BooleanField(default=False)
    settings_vaccines_export             = models.BooleanField(default=False)
    settings_doc_types_export            = models.BooleanField(default=False)
    settings_prof_cards_export           = models.BooleanField(default=False)
    settings_user_profiles_export        = models.BooleanField(default=False)
    settings_list_additionals_export     = models.BooleanField(default=False)
    settings_crew_roles_export           = models.BooleanField(default=False)
    settings_accommodations_export       = models.BooleanField(default=False)
    settings_airports_export             = models.BooleanField(default=False)
    settings_airlines_export             = models.BooleanField(default=False)
    settings_bus_maps_export             = models.BooleanField(default=False)
    settings_contract_clauses_export     = models.BooleanField(default=False)
    settings_payment_methods_export      = models.BooleanField(default=False)
    settings_exchange_rates_export       = models.BooleanField(default=False)
    settings_terms_export                = models.BooleanField(default=False)
    settings_operating_company_export    = models.BooleanField(default=False)
    settings_itinerary_categories_export = models.BooleanField(default=False)
    # Granularidade de massa completada nos campos de Roteiro (antes só item a item)
    settings_itinerary_categories_bulk_delete = models.BooleanField(default=False)

    # Log do sistema — por área usa a mesma permissão "_view_logs" de cada
    # área (passengers_view_logs, lists_view_logs, agencies_view_logs,
    # users_view_logs, settings_view_logs), em vez de duplicar aqui.
    log_view       = models.BooleanField(default=False)
    log_page_views = models.BooleanField(default=False)

    # ── Lixeira (soft-delete) do USUÁRIO — nunca é removido de fato do banco.
    # Fica aqui (não dá pra adicionar campo direto no User do Django).
    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    # O QUE A AGÊNCIA FEZ COM ESTE ACESSO. Existe para o caminho de VOLTA:
    # quando a agência reativa, só desfaz o que ELA fez. Sem essas marcas,
    # reativar uma agência devolveria acesso a quem foi bloqueado
    # individualmente, por outro motivo, e ninguém perceberia.
    #
    # São DUAS marcas, e não uma, porque são duas decisões independentes: dá
    # para estar bloqueado à mão E excluído pela agência ao mesmo tempo. Com um
    # campo só, restaurar a agência reativava quem você tinha tirado do ar — foi
    # o que o teste mostrou. Ver `agencies/cascata.py`.
    bloqueio_da_agencia = models.BooleanField('Bloqueado pela agência', default=False, db_default=False)
    exclusao_da_agencia = models.BooleanField('Excluído pela agência', default=False, db_default=False)

    # ── Identidade da pessoa ──────────────────────────────────────────────────
    # Na operadora o E-MAIL É DO CARGO, não da pessoa: quem sai leva o crachá,
    # não o endereço — operacional02@ passa para quem assumir a vaga. Então o
    # e-mail não serve como identidade; quem diz de quem é a conta é o CPF.
    # Guardado só com dígitos. Único entre os usuários NÃO excluídos (ver a
    # constraint abaixo); um CPF que aparece na lixeira significa "essa pessoa
    # já teve conta aqui" — o cadastro oferece restaurar em vez de duplicar.
    cpf = models.CharField('CPF', max_length=11, blank=True, default='', db_index=True)
    # E-mail que a conta tinha quando foi excluída. Some do User (para liberar o
    # endereço na hora) mas fica registrado aqui, senão a lixeira viraria uma
    # lista de contas sem identificação nenhuma.
    former_email = models.EmailField('E-mail anterior', blank=True, default='')

    # ── Termos e condições — quando o usuário aceitou por último. Se os
    # termos forem editados depois dessa data, precisa aceitar de novo.
    terms_accepted_at = models.DateTimeField('Termos aceitos em', null=True, blank=True)

    class Meta:
        verbose_name = 'Permissões de usuário'
        verbose_name_plural = 'Permissões de usuários'
        constraints = [
            # Dois usuários ATIVOS não podem ser a mesma pessoa. Na lixeira pode
            # repetir: é o histórico de quem já passou por aqui.
            models.UniqueConstraint(
                fields=['cpf'],
                condition=models.Q(is_deleted=False) & ~models.Q(cpf=''),
                name='uniq_cpf_usuario_ativo',
            ),
        ]

    def __str__(self):
        return f'Permissões de {self.user.username}'


class InviteToken(models.Model):
    email       = models.EmailField()
    first_name  = models.CharField(max_length=100, blank=True)
    last_name   = models.CharField(max_length=100, blank=True)
    is_staff    = models.BooleanField(default=False)
    token       = models.UUIDField(default=uuid.uuid4, unique=True)
    created_by  = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='sent_invites')
    created_at  = models.DateTimeField(auto_now_add=True)
    expires_at  = models.DateTimeField()
    used        = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']

    def save(self, *args, **kwargs):
        if not self.expires_at:
            self.expires_at = timezone.now() + timedelta(days=7)
        super().save(*args, **kwargs)

    @property
    def is_valid(self):
        return not self.used and timezone.now() < self.expires_at


class TwoFactorConfig(models.Model):
    """Autenticação em duas etapas de UM usuário (aplicativo autenticador, TOTP).

    Fica fora de `UserPermissions` de propósito: permissão é o que a pessoa pode
    fazer, isto é como ela prova quem é. E, sobretudo, esta tabela guarda segredo
    — ela não pode ser arrastada por serializer genérico de usuário junto com
    nome e telefone.

    O segredo NUNCA fica em texto: os dois campos abaixo guardam o resultado do
    Fernet (users_api/twofa.py). O que já foi confirmado e o que ainda está em
    configuração vivem separados, para que abandonar a configuração no meio não
    deixe ninguém com 2FA meio ativado.
    """
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='two_factor',
                                verbose_name='Usuário')
    is_enabled = models.BooleanField('Ativado', default=False, db_index=True)

    secret_encrypted = models.TextField('Segredo (cifrado)', blank=True, default='')
    # Segredo da configuração em andamento: só vira `secret_encrypted` quando o
    # usuário prova, com um código, que o aplicativo dele está lendo certo.
    pending_secret_encrypted = models.TextField('Segredo pendente (cifrado)', blank=True, default='')
    pending_created_at = models.DateTimeField('Pendente desde', null=True, blank=True)

    # Contador da última janela TOTP aceita — trava de reuso do mesmo código.
    last_totp_counter = models.BigIntegerField('Último contador TOTP', null=True, blank=True)
    # Versão da chave de criptografia com que o segredo foi gravado. Serve à
    # rotação: dá para saber o que já foi regravado com a chave nova.
    key_version = models.PositiveSmallIntegerField('Versão da chave', default=1)

    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    enabled_at = models.DateTimeField('Ativado em', null=True, blank=True)
    last_used_at = models.DateTimeField('Último uso', null=True, blank=True)

    class Meta:
        verbose_name = 'Autenticação em duas etapas'
        verbose_name_plural = 'Autenticações em duas etapas'

    def __str__(self):
        # Sem nada do segredo aqui: este texto vai para log de auditoria e admin.
        return f'2FA de {self.user_id} ({"ativo" if self.is_enabled else "inativo"})'

    @property
    def recovery_remaining(self):
        return self.recovery_codes.filter(used_at__isnull=True).count()


class TwoFactorRecoveryCode(models.Model):
    """Código de recuperação de uso único (entra no lugar do aplicativo).

    Guardado só como HASH — a lista em texto existe uma única vez, na tela em
    que foi gerada. `used_at` é o que impede o segundo uso, e é preenchido por
    UPDATE condicional (twofa.consumir_codigo_recuperacao) para que dois pedidos
    ao mesmo tempo não gastem o mesmo código duas vezes.
    """
    config = models.ForeignKey(TwoFactorConfig, on_delete=models.CASCADE,
                               related_name='recovery_codes', verbose_name='2FA')
    code_hash = models.CharField('Hash do código', max_length=255)
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    used_at = models.DateTimeField('Usado em', null=True, blank=True)

    class Meta:
        verbose_name = 'Código de recuperação'
        verbose_name_plural = 'Códigos de recuperação'
        ordering = ['id']

    def __str__(self):
        return f'Código de recuperação #{self.pk} ({"usado" if self.used_at else "disponível"})'
