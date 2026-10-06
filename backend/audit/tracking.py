"""
Rastreamento automático de mudanças via sinais Django.
Registra qualquer create/update/delete nos modelos listados em TRACKED_MODELS.
"""
import logging
import time as _time
from django.db import transaction
from django.db.models.signals import pre_save, post_save, post_delete
from .middleware import get_current_user, get_current_ip, get_current_source

_log = logging.getLogger('audit')

# Snapshot de avatar reutilizado entre logs próximos (ver _snapshot_actor_avatar).
_AVATAR_CACHE = {}
_AVATAR_TTL = 300  # segundos


def _snapshot_actor_avatar(user):
    """Congela a foto atual do autor numa cópia compartilhada (AuditActorAvatar),
    deduplicada pelo caminho do arquivo original. Copia a imagem só na PRIMEIRA vez
    que aquela foto aparece; depois só reaproveita a linha. Retorna a instância (ou
    None se não há foto / falha). Best-effort: nunca derruba a gravação do log."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    try:
        perms = getattr(user, 'permissions', None)
        av = getattr(perms, 'avatar', None) if perms else None
        name = getattr(av, 'name', '') if av else ''
        if not name:
            return None
        from .models import AuditActorAvatar
        # Cache curto por caminho da foto: todo log gravado pagava 1 SELECT aqui
        # (e são muitos logs — cada escrita e cada page-view). O snapshot é
        # imutável por source_name, então reusar por alguns minutos é seguro.
        hit = _AVATAR_CACHE.get(name)
        if hit and hit[0] > _time.monotonic():
            return hit[1]
        existing = AuditActorAvatar.objects.filter(source_name=name).first()
        if existing:
            _AVATAR_CACHE[name] = (_time.monotonic() + _AVATAR_TTL, existing)
            return existing
        import os
        from django.db import IntegrityError
        from django.core.files.base import ContentFile
        av.open('rb')
        try:
            data = av.read()
        finally:
            av.close()
        snap = AuditActorAvatar(source_name=name)
        try:
            snap.image.save(os.path.basename(name), ContentFile(data), save=True)
        except IntegrityError:
            # Corrida: outro log criou a mesma foto ao mesmo tempo — reaproveita.
            return AuditActorAvatar.objects.filter(source_name=name).first()
        _AVATAR_CACHE[name] = (_time.monotonic() + _AVATAR_TTL, snap)
        return snap
    except Exception:
        _log.exception('Falha ao congelar avatar de auditoria')
        return None


def _safe_create(**kwargs):
    """Grava um AuditLog isolando a escrita num savepoint próprio.

    A auditoria roda DENTRO da transação da operação do usuário (post_save/
    post_delete). Se a gravação do log falhasse, ela abortaria a transação
    inteira e derrubaria a ação real (salvar hotel, custo, etc.). O savepoint
    garante que uma falha de auditoria role atrás só o log — nunca a operação.
    O registro confiável continua no back-end; só deixamos de matar o pedido
    legítimo por causa de um erro de logging."""
    from .models import AuditLog
    # Congela a foto do autor no momento do log (fora do savepoint do log: se falhar,
    # não rola atrás nada; o log ainda é gravado, só sem a foto congelada).
    if 'actor_avatar' not in kwargs:
        kwargs['actor_avatar'] = _snapshot_actor_avatar(kwargs.get('user'))
    try:
        with transaction.atomic():
            AuditLog.objects.create(**kwargs)
    except Exception:
        _log.exception('Falha ao gravar AuditLog (%s %s)',
                       kwargs.get('action'), kwargs.get('model_name'))

# {NomeDoModel: 'Rótulo legível'}
TRACKED_MODELS = {
    'User':               'Usuário',
    'Passenger':          'Passageiro',
    'PassengerDocument':  'Documento',
    'Agency':             'Agência',
    'Fornecedor':         'Fornecedor',
    # As pessoas e as CONTAS do fornecedor são linhas próprias, e não campos da
    # ficha: o diff do fornecedor não as alcançaria. A conta entra aqui por um
    # motivo específico — "quem trocou a chave PIX deste fornecedor?" é pergunta
    # de fraude, e ela precisa de resposta com nome e hora.
    'FornecedorContato':  'Contato do fornecedor',
    'FornecedorConta':    'Conta do fornecedor',
    'Trip':               'Viagem',
    'PassengerList':      'Lista de Passageiros',
    'ListEnrollment':     'Passageiro na lista',
    'Supplier':           'Fornecedor',
    'ListAdditional':     'Adicional',
    'CustomDocType':      'Tipo de documento',
    'CustomDocField':     'Campo de documento',
    'ConfigProfession':     'Profissão',
    'ConfigLanguage':       'Idioma',
    'ConfigCountry':        'País',
    'ConfigState':          'Estado',
    'ConfigCity':           'Cidade',
    # Nome alternativo de um lugar. Só o que alguém escreve à mão chega aqui: a
    # importação da internet grava em lote (`bulk_create`), que não dispara
    # signal — e 136 mil linhas de importação não contam história nenhuma.
    'ConfigPlaceName':      'Outro nome do lugar',
    'ConfigVaccine':        'Vacina',
    'ConfigGender':         'Gênero',
    'ConfigProfCard':       'Carteira profissional',
    'ConfigAccommodation':  'Tipo de acomodação',
    'ConfigShipCabin':      'Categoria de cabine',
    'ConfigFlightClass':    'Classe de voo',
    'ConfigItineraryCategory': 'Categoria do roteiro',
    'ConfigMaritimeCompany':'Companhia marítima',
    'ConfigTerrestreCompany':'Empresa terrestre',
    'ConfigCurrency':       'Moeda',
    'AIPrompt':             'Prompt de IA',
    'ConfigBank':           'Banco',
    'ConfigBankAccountType':'Tipo de conta bancária',
    'ConfigInclusion':      'Item incluso',
    'ConfigSpecialDate':    'Data especial',
    'ConfigContinent':      'Continente',
    'ConfigCopyPreset':     'Preset de cópia de dados',
    'ConfigPaymentMethod':  'Forma de pagamento',
    'ConfigPaymentPlan':    'Plano de pagamento',
    'ConfigExchangeRate':   'Câmbio',
    'ConfigExchangeSettings':'Config. de câmbio',
    'ConfigHotelCategory':  'Categoria de hotel',
    'ConfigHotel':          'Hotel (catálogo)',
    'ConfigHotelMedia':     'Mídia de hotel',
    'ConfigBoat':           'Navio/trem (catálogo)',
    'ConfigBoatMedia':      'Mídia de navio/trem',
    'ConfigBoatSector':     'Cabine do navio/trem',
    'CustomDocFieldOption': 'Opção de campo de documento',
    'CrewRole':             'Equipe técnica',
    'Destination':          'Destino',
    'Airport':              'Aeroporto',
    'Airline':              'Companhia aérea',
    'BusMap':               'Mapa de ônibus',
    'BusMapRow':            'Linha de mapa de ônibus',
    'BusMapMedia':          'Mídia de ônibus',
    'PermissionProfile':    'Perfil de permissão',
    'UserPermissions':      'Permissões de usuário',
    'OperatingCompany':     'Empresa operadora',
    'TermsAndConditions':   'Termos e condições',
    'SystemSettings':       'Configuração do sistema',
    'AgencyMember':         'Membro de agência',
    'Enrollment':           'Inscrição',
    'Roteiro':              'Roteiro da viagem',
    'Room':                 'Quarto',
    'ListTask':             'Tarefa da lista',
    'Itinerary':                'Roteiro',
    'ItineraryImage':           'Imagem do roteiro',
    # Cadastro de negócio como os irmãos acima: tem nome, datas de início e fim
    # e decide o que some da vitrine enquanto está no ar. Quem tirou a lâmina do
    # ar — e quando — é exatamente o tipo de pergunta que o log responde.
    'ItineraryPromotion':       'Promoção do roteiro',
    'ItineraryDeparture':       'Aeroporto de partida',
    'ItineraryFlight':          'Voo',
    'ItineraryHotel':           'Hotel do roteiro',
    'ItineraryBoat':            'Barco do roteiro',
    'ItineraryTerrestreDeparture': 'Cidade de partida (terrestre)',
    'ItineraryTerrestreLeg':    'Trecho terrestre',
    'ItineraryCostItem':        'Item de custo do roteiro',
    'ItineraryCostPayment':     'Custo real (pagamento)',
    'ItineraryInventoryBlock':  'Bloqueio de disponibilidade',
    'ItineraryCurrencyRate':    'Câmbio travado do roteiro',
    'Contract':                 'Contrato',
    'ContractAccommodationLine':'Acomodação do contrato',
    'ContractGuest':            'Hóspede do contrato',
    'ContractInstallment':      'Parcela do contrato',
    'ContractAdjustment':       'Ajuste do contrato',
    'ContractClause':           'Cláusula de contrato',
    'ItineraryFieldTemplate':   'Template de campo (roteiro)',
    # Modelos de negócio que estavam FORA da whitelist (auditoria zero) — incluídos.
    'Lamina':                   'Lâmina',
    'VoucherTemplate':          'Template de voucher',
    'ConfigSpecialNeed':        'Necessidade especial',
    'ConfigAllergy':            'Alergia',
    'ConfigCostCategory':       'Categoria de custo',
    'ConfigTrainingCategory':   'Categoria de treinamento',
    'ConfigSpeaker':            'Palestrante',
    'ConfigPricingSkeleton':    'Esqueleto de valores',
    'ConfigPricingSkeletonItem': 'Linha do esqueleto de valores',
    'ConfigFlightSegment':      'Segmento de voo (custo)',
    # Configurações que ficaram de fora quando a tela delas foi criada. Toda
    # linha de Configurações é auditada — cadastrar, editar e apagar aparecem no
    # Log do Sistema. Ver `tests_config_coverage.py`: ele quebra quando entra um
    # modelo novo de Configurações sem rótulo aqui, para isto não se repetir.
    'ConfigJobRole':            'Cargo',
    # O GRUPO da pessoa na operadora ("Time de FIT", "Comercial"). Veio com a
    # saída da tela de Contatos: ele decide como o site agrupa a equipe na
    # página pública, então mudar um grupo muda o que o cliente vê — é log.
    'ConfigTeam':               'Grupo da equipe',
    'AIConnector':              'Conector de IA',
    'PaymentGateway':           'Adquirente (gateway)',
    'CardBrand':                'Bandeira de cartão',
    'GatewayFee':               'Taxa de cartão',
    'ReservationSettings':      'Config. de reservas',
    'DocumentTemplateConfig':   'Modelo de documento',
    # O texto que o guia leva impresso para acionar o seguro. Ficou de fora
    # quando foi criado, junto com o combo pré-viagem: é um texto só para a
    # operadora inteira, e mudá-lo muda a folha de TODA viagem nova — o tipo
    # de mudança que alguém precisa conseguir rastrear depois.
    'InsuranceSteps':           'Acionamento do seguro',
    'PaymentSettings':          'Arredondamento padrão dos pagamentos',
    # ── Faltavam: linhas do negócio que ninguém via mudar ──────────────────
    'ContactDepartment':        'Departamento (contatos)',
    'ContactPerson':            'Contato',
    'ContractInstallmentPayment': 'Recebimento de parcela',
    'ContractOptional':         'Opcional do contrato',
    'ItineraryBus':             'Ônibus do roteiro',
    'ItineraryMapPoint':        'Ponto do mapa',
    'ItineraryPricingConfig':   'Configuração do cálculo',
    'ItineraryDocument':        'Documento do roteiro',
    'ItineraryDocumentFolder':  'Pasta de documentos do roteiro',
    'UserColorPalette':         'Paleta de cores',
    'DocumentRequest':          'Pedido de documento ao passageiro',
    'Reservation':              'Reserva',
    'ReservationRoom':          'Quarto/cabine da reserva',
    'SiteContent':              'Conteúdo do site',
    'HomeContent':              'Página inicial do site',
    'HomeDestinationCard':      'Card de destino (site)',
    'SitePartner':              'Parceiro (site)',
    'SitePressItem':            'Matéria na mídia (site)',
    'SiteHeroPhoto':            'Foto de capa (site)',
    'Training':                 'Treinamento',
    'VoucherList':              'Voucher da lista',
    'Lead':                     'Lead do site',
    'Curriculo':                'Currículo do site',
}

# Campos a ignorar no diff. IMPORTANTE: nenhum campo aqui é omitido "às escondidas"
# — cada um é técnico e/ou tem o evento coberto por outro caminho:
#   * file / file_size / mime_type / preview_url / download_url —
#     metadados físicos do arquivo (caminho/uuid/tamanho). O CICLO DE VIDA do arquivo
#     JÁ é auditado: a CRIAÇÃO de um registro com arquivo vira ação 'upload'
#     (instance_has_file), a exclusão vira 'delete', e downloads são logados à parte
#     (log_event 'download'). Renomear/editar metadados legíveis (doc_type, número,
#     legenda, etc.) NÃO está aqui, então continua aparecendo no diff.
#   * signed_file — arquivo do contrato assinado: a mudança de ETAPA já registra o evento.
#   * password / last_login — sensível/ruído.
SKIP_FIELDS = {
    'password', 'last_login', 'file',
    'file_size', 'mime_type', 'preview_url', 'download_url',
    'signed_file',  # arquivo do contrato assinado — a mudança de etapa já registra o evento
    'updated_at', 'created_at',  # campos meta — sempre mudam, geram ruído
    # Roteiro: campos internos/derivados que não interessam ao log
    'published_data', 'published_at', 'has_unpublished_changes', 'order', 'edit_key',
    'signing_version', 'revision',  # versões internas (contrato / lista) — só ruído
    # Índice de busca (core/busca_normalizada.py): coluna DERIVADA, refeita a
    # cada gravação. Ela não é uma mudança que alguém fez — é a cópia
    # normalizada do que já está logado ao lado, e mostrá-la encheria o
    # histórico de linhas como "Índice de busca: ' vendas 101 ' → ' vendas 102 '"
    # ao lado da mudança de verdade ("Título: Vendas 101 → Vendas 102").
    'busca',
}

# Rótulos amigáveis de campos comuns
FIELD_LABELS = {
    # Usuário / Passageiro
    'first_name': 'Nome', 'last_name': 'Sobrenome', 'full_name': 'Nome completo',
    'email': 'E-mail', 'username': 'Login', 'is_staff': 'Administrador',
    # OS TELEFONES SE CHAMAM COMO NA FICHA (24/09/2026): o da pessoa é o
    # CELULAR (`phone1`) e os outros dois são os contatos de emergência. O log
    # tem de dizer o mesmo nome que a tela — senão quem lê a alteração procura
    # na ficha um campo que não existe com aquele nome.
    'is_active': 'Ativo', 'phone1': 'Celular', 'phone2': 'Contato de emergência 1',
    'mobile': 'Contato de emergência 2', 'cpf': 'CPF', 'birth_date': 'Data de nascimento',
    'nationality': 'Nacionalidade', 'gender': 'Gênero', 'profession': 'Profissão',
    'status': 'Status', 'notes': 'Observações', 'street': 'Endereço',
    'city': 'Cidade', 'state': 'Estado', 'country': 'País', 'cep': 'CEP',
    'is_foreign': 'Estrangeiro', 'is_guide': 'Guia', 'is_verified': 'Verificado',
    'diet_type': 'Alimentação', 'diet_notes': 'Obs. alimentação',
    'passport': 'Passaporte', 'passport_expiry': 'Validade do passaporte',
    'passport_issue': 'Emissão do passaporte',
    'rg': 'RG', 'rg_issue_date': 'Emissão do RG', 'rg_issuer': 'Órgão emissor',
    'rne': 'RNE', 'rne_expiry': 'Validade do RNE',
    'seat_preference': 'Preferência de assento', 'seat_position': 'Posição no assento',
    'flight_class': 'Classe do voo',
    # Documento
    'doc_type': 'Tipo', 'doc_number': 'Número', 'issued_date': 'Emissão',
    'expiry_date': 'Validade', 'issued_by': 'Emissor',
    # Genérico
    'label': 'Nome', 'name': 'Nome', 'key': 'Chave', 'order': 'Ordem',
    'color': 'Cor', 'icon': 'Ícone', 'capacity': 'Capacidade',
    'is_couple': 'É casal',
    # ListEnrollment — inscrição na lista de passageiros
    'passenger': 'Passageiro', 'passenger_list': 'Lista',
    'agency': 'Agência', 'responsible_user': 'Responsável',
    'accommodation': 'Acomodação',
    'enrollment_status': 'Status na lista',
    'pending_until': 'Pendente até', 'pending_reason': 'Motivo da pendência',
    'is_block': 'É bloqueio', 'block_agency': 'Agência (bloqueio)',
    'block_quantity': 'Vagas (bloqueio)',
    'order_in_list': 'Ordem na lista',
    # PassengerList — lista / viagem
    'list_type': 'Tipo de lista', 'category': 'Categoria',
    'block_capacity': 'Capacidade de bloqueio',
    'total_accommodations': 'Total de acomodações',
    'start_date': 'Data de início', 'end_date': 'Data de término',
    'required_documents': 'Documentos requeridos',
    # Contrato
    'stage': 'Etapa', 'sent_at': 'Enviado em', 'signed_at': 'Assinado em',
    'reservation_number': 'Nº da reserva', 'package_name': 'Pacote',
    'contratante': 'Contratante', 'contract_date': 'Data do contrato',
    'departure_date': 'Data de embarque', 'return_date': 'Data de retorno',
    'signature_type': 'Tipo de assinatura', 'total_value': 'Valor total',
    'passenger_list': 'Lista', 'itinerary': 'Roteiro', 'created_by': 'Criado por',
    'total_usd': 'Total (USD)', 'total_brl': 'Total (BRL)', 'exchange_rate': 'Câmbio',
    'a_vista_discount_usd': 'Desconto à vista (USD)', 'a_vista_discount_mode': 'Desconto à vista (tipo)',
    'received_down_payment_brl': 'Entrada recebida (BRL)', 'received_installments_brl': 'Parcelas recebidas (BRL)',
    # Arredondamento: o padrão global (PaymentSettings) e o do roteiro que se
    # desgruda dele (Itinerary.*_rounding) usam os mesmos nomes de campo.
    # Campos que existem em quase todo modelo e não têm verbose_name próprio —
    # sem isto o log mostrava a coluna crua ("is_deleted", "pinned_position").
    'is_deleted': 'Na lixeira', 'deleted_at': 'Apagado em', 'status': 'Situação',
    'visibility': 'Visibilidade', 'linked': 'Vinculado', 'pinned_position': 'Posição fixada',
    'is_active': 'Ativo', 'created_by': 'Criado por', 'owner': 'Dono', 'user': 'Usuário',
    'is_published': 'Publicado',
    'down_payment_rounding': 'Arredondamento da entrada (R$)',
    'installment_rounding': 'Arredondamento das parcelas (R$)',
    'invoice_number': 'Nº da fatura', 'invoice_date': 'Data da fatura', 'observations': 'Observações',
    'package_name': 'Pacote', 'departure_airport': 'Aeroporto de embarque', 'review_note': 'Nota de revisão',
    'payment_type': 'Forma de pagamento', 'seller': 'Vendedor', 'clauses': 'Cláusulas',
    'room_group': 'Grupo (quarto)', 'accommodation_type': 'Tipo de acomodação',
    'payer_name': 'Pagante', 'payer_document': 'Doc. do pagante',
    # ── Roteiro (Itinerary) e filhos ──
    'slug': 'Slug', 'trip_type': 'Tipo', 'product_kind': 'Modalidade', 'product_origin': 'Origem do produto',
    'has_voo': 'Transporte aéreo', 'has_barco': 'Transporte marítimo',
    'has_terrestre': 'Transporte terrestre', 'continent': 'Continente',
    'maritime_company': 'Companhia marítima', 'baggage': 'Bagagem',
    'base_currency': 'Moeda base', 'custom_clauses': 'Cláusulas personalizadas',
    'payment_plan': 'Plano de pagamento', 'payment_plans': 'Planos de pagamento',
    'a_vista_discount_mode': 'Desconto à vista (tipo)', 'a_vista_discount_value': 'Desconto à vista (valor)',
    'a_vista_payment_method': 'Forma à vista', 'is_published': 'Publicado',
    'info_general': 'A experiência', 'info_included': 'O que está incluso',
    'info_not_included': 'O que não está incluso', 'info_optionals': 'Opcionais',
    'info_documents': 'Documentos necessários',
    'info_insurance': 'Seguro',
    'info_extras': 'Extras', 'info_lamina': 'Texto da lâmina',
    'info_weather': 'Clima previsto', 'info_what_to_bring': 'O que levar',
    'flight_notes': 'Observações dos voos', 'hotel_notes': 'Observações dos hotéis',
    'accommodation_notes': 'Observações dos valores', 'terrestre_notes': 'Observações do terrestre',
    'boat_notes': 'Observações do navio/trem', 'notes': 'Observações',
    'subtitle': 'Subtítulo', 'nights_override': 'Noites (manual)',
    # Roteiro — hotéis / barcos / voos / imagens / documentos
    'check_in': 'Check-in', 'check_out': 'Check-out', 'address': 'Endereço', 'phone': 'Telefone',
    'config_hotel': 'Hotel (catálogo)', 'config_hotel_linked': 'Vínculo com catálogo',
    'config_boat': 'Barco (catálogo)', 'config_boat_linked': 'Vínculo com catálogo',
    'airline': 'Companhia aérea', 'flight_number': 'Número do voo',
    'origin': 'Origem', 'destination': 'Destino', 'departs_at': 'Saída', 'arrives_at': 'Chegada',
    'service_number': 'Identificação', 'company': 'Empresa', 'departure': 'Partida',
    'caption': 'Legenda', 'kind': 'Tipo', 'image': 'Imagem', 'day': 'Dia',
    'value_per_person': 'Valor por pessoa', 'taxes': 'Taxas', 'url': 'Link',
    'flight_departure': 'Partida (aéreo)', 'terrestre_departure': 'Partida (terrestre)',
}

# Os campos de MODELO DE TEXTO do roteiro (`..._template` e `..._template_linked`)
# ganham rótulo por REGRA, em `rotulo_do_campo` — a lista escrita à mão aqui tinha
# envelhecido: nomeava campos que não existem mais ('tips', 'promo_rules') e não
# conhecia os que nasceram depois (lâmina, clima, o que levar, e as observações de
# cada aba), que apareciam no log como "info_weather_template_linked".


def serialize_value(value):
    if value is None:
        return None
    if hasattr(value, 'pk'):
        return str(value)
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, bool):
        return 'Sim' if value else 'Não'
    # LISTA (campo JSON com vários valores, ex.: os estados de um cargo por
    # região). Quem lê o log quer "RS, SC" — não "['RS', 'SC']", que é como o
    # Python escreve para o Python. Vazia vira travessão, que é como as telas
    # dizem "nada".
    if isinstance(value, (list, tuple)):
        return ', '.join(str(v) for v in value) if value else '—'
    return str(value)


def instance_has_file(instance):
    """True se o modelo tem um FileField/ImageField preenchido — usado para logar
    a CRIAÇÃO desses registros como 'upload' (Enviado) em vez de 'create'."""
    from django.db.models import FileField
    for f in instance._meta.concrete_fields:
        if isinstance(f, FileField):
            try:
                if getattr(instance, f.name, None):
                    return True
            except Exception:
                pass
    return False


def rotulo_do_campo(model, nome):
    """Como o campo se chama NO LOG.

    A lista `FIELD_LABELS` manda (é ela que unifica nomes iguais entre modelos
    diferentes). Faltando ali, vale o `verbose_name` que o próprio model já
    declara — e quase todo campo do sistema declara, em português. Antes o log
    caía direto no nome da COLUNA: quem lia o histórico de um recebimento via
    "value_brl: 200 → 250" em vez de "Valor (BRL)". Sem fonte nenhuma, sobra o
    nome cru, que ainda é melhor que esconder a mudança."""
    if nome in FIELD_LABELS:
        return FIELD_LABELS[nome]
    # Modelo de texto: o rótulo sai do campo que ele preenche.
    for sufixo, prefixo in (('_template_linked', 'Vínculo do modelo'), ('_template', 'Modelo de texto')):
        if nome.endswith(sufixo):
            return f'{prefixo} · {rotulo_do_campo(model, nome[: -len(sufixo)])}'
    try:
        f = model._meta.get_field(nome)
        vn = str(getattr(f, 'verbose_name', '') or '')
        if vn and vn != nome.replace('_', ' '):
            return vn[:1].upper() + vn[1:]
    except Exception:
        pass
    return nome


def obj_to_dict(instance):
    result = {}
    model = type(instance)
    for field in instance._meta.get_fields():
        if not hasattr(field, 'column'):
            continue
        # LISTAS (M2M) ficam de fora: o valor aqui é o gerenciador da relação, e
        # o log escrevia a representação dele — "config_api.ConfigCity.None" — no
        # lugar das cidades. Ler a lista de verdade custaria uma consulta por
        # relação em TODA gravação de todo modelo rastreado; quem precisa
        # registrar a lista faz isso de propósito, como o serializer do roteiro
        # (que compara países, cidades, inclusos e agências no diff dele).
        if getattr(field, 'many_to_many', False):
            continue
        name = field.name
        if name in SKIP_FIELDS:
            continue
        try:
            value = getattr(instance, name)
            result[rotulo_do_campo(model, name)] = serialize_value(value)
        except Exception:
            pass
    return result


def user_display(user):
    if not user:
        return 'Sistema'
    name = f'{user.first_name} {user.last_name}'.strip()
    return name or user.email or user.username


def resolve_source(user):
    """Origem do evento: 'csv' quando a requisição marcou importação de planilha;
    senão 'user' se há usuário autenticado, ou 'system' (automático)."""
    src = get_current_source()
    if src:
        return src
    return 'user' if getattr(user, 'is_authenticated', False) else 'system'


def log_event(action, *, model_name, model_label, object_id='', object_repr='', changes=None, user=None):
    """Registra um evento de auditoria manual — para mutações que os signals não
    capturam (bulk update/create, M2M .set(), reorders, downloads, actions).
    Reutilizável por qualquer app."""
    from .models import AuditLog
    if user is None:
        user = get_current_user()
    authed = getattr(user, 'is_authenticated', False)
    _safe_create(
        user=user if authed else None,
        user_display=user_display(user) if authed else 'Sistema',
        source=resolve_source(user if authed else None),
        action=action, model_name=model_name, model_label=model_label,
        object_id=str(object_id or ''), object_repr=str(object_repr or '')[:500],
        changes=changes or {}, ip_address=get_current_ip(),
    )


def log_field_propagation(instances, new_values, *, model_name, model_label, action='update'):
    """Loga um update de campos APLICADO EM MASSA (`QuerySet.update`, que burla o
    signal) linha a linha, com diff antes/depois só dos campos que realmente mudaram.
    `instances` = objetos com os valores ANTIGOS (capturados ANTES do update);
    `new_values` = dict {campo: novo_valor}. Nada é logado para linhas sem mudança."""
    for inst in instances:
        changes = {}
        for field, new in new_values.items():
            old = getattr(inst, field, None)
            if old != new:
                changes[rotulo_do_campo(type(inst), field)] = {
                    'antes': serialize_value(old), 'depois': serialize_value(new)}
        if changes:
            log_event(action, model_name=model_name, model_label=model_label,
                      object_id=inst.pk, object_repr=str(inst), changes=changes)


def check_tracked_model_collisions():
    """A whitelist é chaveada pelo NOME PURO da classe. Isso é intencional para
    COMPATIBILIDADE: o `model_name` gravado no log e todos os filtros/drills de
    consulta (e o frontend) usam o nome puro, que é ÚNICO hoje. O risco é uma COLISÃO
    FUTURA — dois modelos de apps diferentes com o mesmo nome de classe fariam o
    signal rastrear/rotular o modelo errado, silenciosamente. Este guard roda no
    startup e AVISA (loud) se isso acontecer, para o hazard deixar de ser silencioso.
    Retorna a lista de nomes em colisão (para testes)."""
    from django.apps import apps
    by_name = {}
    for m in apps.get_models():
        by_name.setdefault(m.__name__, []).append(m._meta.label)
    collided = []
    for name in TRACKED_MODELS:
        labels = by_name.get(name, [])
        if len(labels) > 1:
            collided.append(name)
            _log.warning('AUDITORIA: nome de modelo rastreado %r existe em múltiplos apps %s — '
                         'o signal usa o nome PURO e pode rastrear/rotular o modelo errado. '
                         'Desambigue (renomeie a classe ou trate por app_label).', name, labels)
    return collided


def log_bulk_delete(instances, *, model_name, model_label):
    """Loga a exclusão de linhas removidas por `QuerySet.delete()` (fast-path, que NÃO
    dispara `post_delete`). Chame ANTES do delete, com a lista já materializada."""
    for inst in instances:
        try:
            repr_str = str(inst)
        except Exception:
            repr_str = f'{model_name}#{getattr(inst, "pk", "")}'
        log_event('delete', model_name=model_name, model_label=model_label,
                  object_id=getattr(inst, 'pk', ''), object_repr=repr_str, changes={})


# ── Captura estado antes do save ────────────────────────────────────────────

_FK_NAMES_CACHE = {}  # sender -> [nomes de FK] (para select_related do snapshot)


def _fk_field_names(sender):
    names = _FK_NAMES_CACHE.get(sender)
    if names is None:
        names = [f.name for f in sender._meta.concrete_fields
                 if f.is_relation and f.related_model is not None]
        _FK_NAMES_CACHE[sender] = names
    return names


def capture_pre_save(sender, instance, **kwargs):
    if sender.__name__ not in TRACKED_MODELS:
        return
    if not instance.pk:
        instance._audit_old = None
        return
    try:
        # select_related de TODAS as FKs: o obj_to_dict do snapshot resolve o
        # display de cada FK — sem isto era 1 SELECT por FK, em todo save de
        # modelo rastreado (o custo dominante de qualquer escrita).
        qs = sender.objects.all()
        fks = _fk_field_names(sender)
        if fks:
            qs = qs.select_related(*fks)
        old = qs.get(pk=instance.pk)
        instance._audit_old = obj_to_dict(old)
        instance._audit_old_inst = old
    except sender.DoesNotExist:
        instance._audit_old = None


# ── Loga após save ───────────────────────────────────────────────────────────

def log_save(sender, instance, created, **kwargs):
    if sender.__name__ not in TRACKED_MODELS:
        return
    # Itinerary/Contract serializers fazem o diff COMPLETO (create e update),
    # incluindo M2M/filhos que o diff escalar não pega, e logam por conta própria
    # — o flag suprime o log parcial do signal (vale para create e update).
    if getattr(instance, '_skip_audit_signal', False):
        return

    # Import aqui para evitar import circular
    from .models import AuditLog

    user = get_current_user()

    if created:
        # Registro com arquivo (imagem/documento/mídia) → é um UPLOAD, não "criação".
        action  = 'upload' if instance_has_file(instance) else 'create'
        changes = obj_to_dict(instance)
        # Referência estruturada do arquivo (nome/tipo/tamanho/chave de storage) —
        # centraliza a captura para todo modelo com FileField rastreado.
        if action == 'upload':
            from .files import capture_instance_file
            m = capture_instance_file(instance)
            if m:
                changes['_file'] = m
    else:
        old = getattr(instance, '_audit_old', None) or {}
        # FKs cujo id NÃO mudou: reaproveita o objeto relacionado já carregado
        # no snapshot (select_related) — evita 1 SELECT por FK não-cacheada ao
        # serializar o estado novo. O conteúdo do log não muda.
        old_inst = getattr(instance, '_audit_old_inst', None)
        if old_inst is not None:
            for f in instance._meta.concrete_fields:
                if not (f.is_relation and f.related_model is not None):
                    continue
                try:
                    if (not f.is_cached(instance)
                            and getattr(instance, f.attname) == getattr(old_inst, f.attname)
                            and f.is_cached(old_inst)):
                        f.set_cached_value(instance, f.get_cached_value(old_inst))
                except Exception:
                    pass
        new = obj_to_dict(instance)
        changes = {
            k: {'antes': old.get(k), 'depois': v}
            for k, v in new.items()
            if old.get(k) != v
        }
        action = 'update'
        if not changes:
            return  # Nada mudou
        # Soft-delete (lixeira) e restauração passam por save(), não por
        # delete() — sem isso, apareceriam no log como "Atualizado" em vez
        # de "Apagado"/"Restaurado", que é o que reflete a ação real.
        if rotulo_do_campo(sender, 'is_deleted') in changes:
            # changes já vem serializado ('Sim'/'Não'), por isso lemos o valor
            # bruto direto da instância em vez do dict de changes.
            action = 'delete' if instance.is_deleted else 'restore'
        # Transições de etapa do contrato ganham ação própria no log, para deixar
        # explícito quando ele foi ENVIADO para assinatura e quando foi ASSINADO/
        # recebido — vale para física, digital e o retorno da Autentique (webhook).
        elif sender.__name__ == 'Contract' and rotulo_do_campo(sender, 'stage') in changes:
            # 'revisao' só é alcançado ao concluir a assinatura (digital/física) → 'sign'.
            action = {'enviado': 'send', 'assinado': 'sign', 'revisao': 'sign', 'em_edicao': 'reopen',
                      'a_faturar': 'approve', 'faturado': 'invoice'}.get(instance.stage, 'update')

    try:
        repr_str = str(instance)[:500]
    except Exception:
        repr_str = f'{sender.__name__}#{instance.pk}'
    _safe_create(
        user=user,
        user_display=user_display(user),
        source=resolve_source(user),
        action=action,
        model_name=sender.__name__,
        model_label=TRACKED_MODELS[sender.__name__],
        object_id=str(instance.pk),
        object_repr=repr_str,
        changes=changes,
        ip_address=get_current_ip(),
    )


# ── Loga após delete ─────────────────────────────────────────────────────────

def log_delete(sender, instance, **kwargs):
    if sender.__name__ not in TRACKED_MODELS:
        return

    from .models import AuditLog

    user = get_current_user()

    try:
        repr_str = str(instance)[:500]
    except Exception:
        repr_str = f'{sender.__name__}#{instance.pk}'
    # Modelos com lixeira (is_deleted) só chegam aqui de verdade através da
    # ação "purge" (exclusão definitiva) — destroy() normal vira save(), não
    # delete(). Pra esses, marca como "purge" em vez de "delete" no log.
    action = 'purge' if hasattr(instance, 'is_deleted') else 'delete'
    changes = obj_to_dict(instance)
    # Guarda os metadados históricos do arquivo excluído — o modal ainda mostra
    # nome/tipo/tamanho e deixa claro que o conteúdo não está mais disponível.
    from .files import capture_instance_file
    m = capture_instance_file(instance)
    if m:
        changes['_file'] = m
    _safe_create(
        user=user,
        user_display=user_display(user),
        source=resolve_source(user),
        action=action,
        model_name=sender.__name__,
        model_label=TRACKED_MODELS[sender.__name__],
        object_id=str(instance.pk),
        object_repr=repr_str,
        changes=changes,
        ip_address=get_current_ip(),
    )


# ── Registro dos sinais ──────────────────────────────────────────────────────

def connect_audit_signals():
    """Conecta os sinais de auditoria POR MODELO rastreado (sender=Model).

    Antes eles eram registrados sem sender (receiver global): além do custo de
    despachar em todo save/delete de QUALQUER modelo, um post_delete global
    desliga o fast-delete do ORM para o projeto inteiro — toda exclusão em
    cascata carregava as linhas em memória para deletar uma a uma. Com o
    registro por modelo, apenas os modelos rastreados pagam esse custo (que é
    o comportamento desejado: o log por linha deles é intencional)."""
    from django.apps import apps
    for model in apps.get_models():
        if model.__name__ not in TRACKED_MODELS:
            continue
        label = model._meta.label
        pre_save.connect(capture_pre_save, sender=model, dispatch_uid=f'audit_pre_save_{label}')
        post_save.connect(log_save, sender=model, dispatch_uid=f'audit_post_save_{label}')
        post_delete.connect(log_delete, sender=model, dispatch_uid=f'audit_post_delete_{label}')
