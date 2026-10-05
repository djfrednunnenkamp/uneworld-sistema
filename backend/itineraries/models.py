import os
import re
import uuid
from decimal import Decimal
from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from core.busca_normalizada import ComBuscaNormalizada
from django.utils.text import slugify

from core.listasDoRoteiro import CAMPOS_DE_LISTA, garantir_ids
from core.storages import public_media_storage


def secure_itinerary_image_path(instance, filename):
    """Nome de arquivo seguro (uuid) — descarta o nome enviado pelo cliente,
    evitando path traversal, colisões e vazamento de informação."""
    ext = os.path.splitext(filename)[1].lower()
    return f"itineraries/{uuid.uuid4().hex}{ext}"


def secure_itinerary_document_path(instance, filename):
    """Igual ao de imagem, para os documentos anexados (aba Observações)."""
    ext = os.path.splitext(filename)[1].lower()
    return f"itineraries/docs/{uuid.uuid4().hex}{ext}"


def secure_itinerary_video_norm_path(instance, filename):
    """Caminho do MP4 NORMALIZADO (tocável no navegador) de um vídeo da galeria."""
    return f"itineraries/video/{uuid.uuid4().hex}.mp4"


def secure_itinerary_video_webm_path(instance, filename):
    """Caminho da versão WebM (VP9/Opus) — fallback p/ navegadores/players sem H.264."""
    return f"itineraries/video/{uuid.uuid4().hex}.webm"


def secure_itinerary_thumb_path(instance, filename):
    """Caminho da THUMBNAIL (JPEG) de um vídeo da galeria."""
    return f"itineraries/thumb/{uuid.uuid4().hex}.jpg"


class Itinerary(ComBuscaNormalizada):
    # O que entra no índice de busca (`core/busca_normalizada.py`):
    # os mesmos campos que o `search_fields` do ViewSet procura.
    CAMPOS_DE_BUSCA = ('name', 'slug',)

    """Roteiro turístico (pacote/itinerário publicável) — distinto da Lista
    de Passageiros (trips.PassengerList): o Roteiro é o "produto" comercial
    (com slug, destinos, países, categoria etc.), enquanto a Lista de
    Passageiros controla a operação de uma viagem específica."""
    TYPE_CHOICES = [
        ('aereo',     'Aéreo'),
        ('terrestre', 'Terrestre'),
        ('maritimo',  'Marítimo'),
        # Ferroviário = trem COM o aéreo (o front acende has_trem e has_voo
        # juntos): é o formato real do produto — voa até a Europa e circula de
        # trem. Não é um transporte terrestre rodoviário.
        ('ferroviario', 'Ferroviário'),
    ]

    name        = models.CharField('Nome da viagem', max_length=300)
    # Linha de apoio do título — o que o nome não cabe dizer ("11 dias · saída
    # garantida", "Réveillon em Lisboa"). Aparece embaixo do nome no roteiro e
    # acompanha o título onde ele for mostrado; vazio = simplesmente não existe.
    subtitle    = models.CharField('Subtítulo', max_length=200, blank=True, default='')
    slug        = models.SlugField('Slug', max_length=350, unique=True, blank=True)
    start_date  = models.DateField('Data de início', null=True, blank=True)
    end_date    = models.DateField('Data de término', null=True, blank=True)
    # Total de noites: normalmente calculado das datas. Se preenchido aqui (manual),
    # sobrepõe o cálculo — para casos em que o número de noites difere do intervalo.
    nights_override = models.PositiveIntegerField('Noites (manual)', null=True, blank=True)
    # (A capacidade NÃO mora mais aqui. Havia um campo `capacity` digitado à mão,
    #  e ele não mandava em nada: quem limita reserva e contrato é a soma dos
    #  bloqueios de assento — ver `itineraries/capacity.py`. Dois números para a
    #  mesma pergunta significam um deles errado, e o errado era o que aparecia
    #  na lâmina que a agência lê.)
    trip_type   = models.CharField('Tipo', max_length=20, choices=TYPE_CHOICES, default='aereo')
    # COMO o roteiro é operado (a modalidade) e DE QUEM ele é (a origem). Eram um
    # interruptor só ("produto próprio da UneWorld, sim/não"), que misturava as
    # duas perguntas: um bloqueio de assentos numa saída regular de parceiro não
    # tinha como ser dito. A ordenação do site ("próprios primeiro") olha a
    # ORIGEM — é o que separa o que é da casa do que é de terceiro.
    PRODUCT_KIND_CHOICES = [
        ('proprio',          'Produto próprio'),
        ('bloqueios',        'Bloqueios'),
        ('saidas_regulares', 'Saídas regulares'),
    ]
    product_kind   = models.CharField('Modalidade', max_length=20,
                                       choices=PRODUCT_KIND_CHOICES, default='proprio')
    PRODUCT_ORIGIN_CHOICES = [('uneworld', 'Produto UneWorld'), ('parceiros', 'Parceiros')]
    product_origin = models.CharField('Origem do produto', max_length=12,
                                       choices=PRODUCT_ORIGIN_CHOICES, default='uneworld')
    # Selo/etiqueta em destaque no canto da capa (ex.: "ÚLTIMAS VAGAS"). Texto +
    # cor de fundo escolhidos pelo usuário; aparece na vitrine e nos previews.
    badge_text     = models.CharField('Texto do selo', max_length=40, blank=True, default='')
    badge_color    = models.CharField('Cor do selo', max_length=7, blank=True, default='')
    # Meios de transporte do roteiro — controlam quais abas aparecem no detalhe
    # (Voo/Barco/Terrestre). Independentes: um roteiro pode ter mais de um.
    has_voo        = models.BooleanField('Transporte aéreo (Voo)', default=False)
    has_barco      = models.BooleanField('Transporte marítimo (Barco)', default=False)
    has_trem       = models.BooleanField('Transporte ferroviário (Trem)', default=False)
    has_terrestre  = models.BooleanField('Transporte terrestre', default=False)
    # Categoria puxa de Configurações › CATEGORIAS DE ROTEIRO. Já puxou de
    # "Categoria de Acomodações" (`ConfigListCategory`), que é o cadastro das
    # listas de passageiros: a tela de Categorias de Roteiro existia e não
    # alimentava nada, e quem cadastrava lá não via a categoria aparecer no
    # roteiro. A migração 0147 levou os nomes em uso para o cadastro certo.
    category    = models.ForeignKey('config_api.ConfigItineraryCategory', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='itineraries', verbose_name='Categoria')
    continent   = models.ForeignKey('config_api.ConfigContinent', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='itineraries', verbose_name='Continente')
    # Continentes (multi-seleção). O FK `continent` acima fica por compatibilidade.
    continents  = models.ManyToManyField('config_api.ConfigContinent', blank=True,
                                          related_name='itineraries_multi', verbose_name='Continentes')

    # ── Classificação (campos migrados do WordPress) ──
    # ADITIVOS: não substituem `trip_type` (choices aereo/terrestre) nem `category`,
    # que continuam existindo e funcionando. `maritime_company` só se aplica a
    # roteiros marítimos/cruzeiros; `cities` são as cidades visitadas.
    maritime_company = models.ForeignKey('config_api.ConfigMaritimeCompany', null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='itineraries',
                                          verbose_name='Companhia marítima')
    cities           = models.ManyToManyField('config_api.ConfigCity', blank=True,
                                               related_name='itineraries', verbose_name='Cidades')
    countries        = models.ManyToManyField('config_api.ConfigCountry', blank=True,
                                               related_name='itineraries', verbose_name='Países')
    airports         = models.ManyToManyField('config_api.Airport', blank=True,
                                               related_name='itineraries', verbose_name='Aeroportos')
    inclusions       = models.ManyToManyField('config_api.ConfigInclusion', blank=True,
                                               related_name='itineraries', verbose_name='Inclusos no pacote')
    # Quantidade por item incluso: {"<inclusion_id>": <qtde>}. Ausente/1 = uma vez.
    inclusion_counts = models.JSONField('Quantidades dos inclusos', default=dict, blank=True)
    special_dates    = models.ManyToManyField('config_api.ConfigSpecialDate', blank=True,
                                               related_name='itineraries', verbose_name='Datas especiais')

    # ── Financeiro ──
    # Moeda base: código ISO-4217 (3 letras). Sem `choices` fixo — as opções vêm
    # das moedas cadastradas no Câmbio (Configurações › Câmbio).
    base_currency             = models.CharField('Moeda base', max_length=3, default='EUR')
    # QUANTO SE DESCONTA de quem não quer a passagem ("sem o aéreo"). É UM VALOR
    # DO ROTEIRO, e não de cada saída: a decisão é comercial, não do bilhete —
    # quem compra sem o aéreo recebe o mesmo desconto saindo de onde sair (Fred,
    # 23/09/2026). Antes vivia em `ItineraryDeparture`, com o argumento de que o
    # bilhete de cada cidade custa o que custa; na prática a operadora anuncia um
    # desconto só, e ter um por saída obrigava a repetir o mesmo número em todas.
    # Vazio = este roteiro não se vende sem o aéreo. Vale para o contrato adiante.
    without_air_value    = models.DecimalField('Desconto sem o aéreo', max_digits=12, decimal_places=2, null=True, blank=True)
    # `db_default` e não só `default`: durante um deploy o container ANTIGO
    # ainda está servindo quando a coluna nasce, e ele não sabe mandar valor
    # para ela — sem padrão no BANCO, todo INSERT dele morre em NOT NULL.
    without_air_currency = models.CharField('Moeda do desconto sem o aéreo', max_length=3, blank=True, default='', db_default='')
    without_air_note     = models.CharField('Observação do sem o aéreo', max_length=200, blank=True, default='', db_default='')

    # Cláusulas do contrato definidas pelo roteiro — o contrato puxa daqui.
    clauses        = models.ManyToManyField('config_api.ContractClause', blank=True, related_name='itineraries', verbose_name='Cláusulas do contrato')
    custom_clauses = models.JSONField('Cláusulas personalizadas', default=list, blank=True)
    # A CLÁUSULA PADRÃO (a com a estrelinha, `ContractClause.is_default`) vale em
    # TODO roteiro sem precisar ser marcada: é a regra da casa. Aqui ficam as
    # exceções — as padrão que ESTE roteiro tirou de propósito.
    #
    # Guardar a exceção, e não a marcação, é o que faz a estrelinha nova aparecer
    # sozinha nos roteiros que já existem (antes, virar padrão só valia para os
    # roteiros criados depois) e o que impede a retirada de ser desfeita no
    # próximo carregamento. Tirar uma padrão exige permissão própria
    # (`roteiros_clausulas_padrao`): é abrir mão de uma regra que a casa decidiu
    # que vale para todos.
    clauses_removed = models.JSONField('Cláusulas padrão removidas deste roteiro', default=list, blank=True)
    # CLÁUSULA QUE DEPENDE DO TRANSPORTE — e da escolha de cada passageiro.
    #
    # O mesmo roteiro é vendido com e sem o transporte: quem compra o aéreo junto
    # e quem chega por conta própria assinam contratos com regras diferentes
    # (bagagem, remarcação, no-show do voo x apresentar-se no destino). Como as
    # duas versões existem ao mesmo tempo, elas não cabem na lista de cláusulas
    # marcadas — que vale para todos.
    #
    # Guardado como {slot: identidade}, com os slots 'aereo_com', 'aereo_sem',
    # 'rodoviario_com' e 'rodoviario_sem'. A identidade é a MESMA convenção do
    # vínculo de cláusula do opcional: número = cláusula do cadastro
    # (ContractClause), 'c_xxxx' = cláusula escrita só para este roteiro (vive em
    # custom_clauses). Slot ausente/vazio = sem cláusula própria naquele caso.
    transport_clauses = models.JSONField('Cláusulas por transporte', default=dict, blank=True)
    # Sugestão de pagamento (SNAPSHOT/cópia): {name, down_payment_percent,
    # installments_count, payment_method, first_due_days, interval_days}. Vem de um
    # Modelo de pagamento das Configurações ou é criada do zero aqui. O contrato lê
    # daqui para oferecer o botão "aplicar sugestão de pagamento". null = sem sugestão.
    payment_plan   = models.JSONField('Sugestão de pagamento', null=True, blank=True)
    # Lista de modelos de pagamento oferecidos por este roteiro (cada um é um
    # snapshot dos campos do modelo + name). Substitui o payment_plan único; o
    # payment_plan continua preenchido com o 1º da lista para compatibilidade
    # com o contrato (que hoje lê um só). Cada item pode ser exclusivo do roteiro
    # ou ter vindo (cópia) de um Modelo global das Configurações.
    payment_plans  = models.JSONField('Modelos de pagamento do roteiro', default=list, blank=True)
    # ARREDONDAMENTO deste roteiro (aba Pagamentos). null = herda o padrão de
    # Configurações › Modelos de pagamento; com valor, o roteiro tem o SEU e
    # mudar o padrão depois não mexe aqui — o mesmo vínculo do desconto à vista,
    # que fica logo abaixo. Ele morava em cada modelo de pagamento: além de
    # exigir abrir modelo por modelo para mudar, dois modelos do mesmo roteiro
    # podiam discordar entre si. É de UM LADO só: ou a entrada, ou as parcelas —
    # o outro absorve a diferença para o total contratado não mudar.
    down_payment_rounding = models.DecimalField('Arredondamento da entrada (R$)', max_digits=8, decimal_places=2, null=True, blank=True)
    installment_rounding  = models.DecimalField('Arredondamento das parcelas (R$)', max_digits=8, decimal_places=2, null=True, blank=True)

    # Override das Opções de pagamento à vista SÓ para este roteiro. a_vista_discount_value
    # NULL = não configurado → usa o padrão do sistema (SystemSettings). Preenchido = usa este.
    A_VISTA_DISCOUNT_MODE_CHOICES = [('percent', '% do total'), ('valor', 'Valor em R$')]
    a_vista_discount_mode   = models.CharField('Tipo do desconto à vista', max_length=10, choices=A_VISTA_DISCOUNT_MODE_CHOICES, default='percent')
    a_vista_discount_value  = models.DecimalField('Desconto à vista (valor ou %)', max_digits=12, decimal_places=2, null=True, blank=True)
    a_vista_payment_method  = models.CharField('Forma de pagamento à vista', max_length=100, blank=True)

    # Aba "Informações do Roteiro": campos de texto rico (HTML), editados na intranet.
    info_general       = models.TextField('A experiência', blank=True, default='')
    info_included      = models.TextField('Incluso no Pacote', blank=True, default='')
    info_not_included  = models.TextField('Não Incluso no Pacote', blank=True, default='')
    info_optionals     = models.TextField('Opcionais', blank=True, default='')
    info_documents     = models.TextField('Documentos Necessários', blank=True, default='')
    info_insurance     = models.TextField('Seguros', blank=True, default='')
    info_extras        = models.TextField('Extras', blank=True, default='')
    info_lamina        = models.TextField('Texto informativo da lâmina', blank=True, default='')
    info_weather        = models.TextField('Clima Previsto', blank=True, default='')
    info_what_to_bring  = models.TextField('O Que Levar', blank=True, default='')
    # Observações por aba (bagagem, políticas, etc.) — editadas nas próprias abas
    # (Voo/Hotéis/Valores/Terrestre/Barco), com suporte a template (igual aos campos
    # de Informações do Roteiro).
    flight_notes        = models.TextField('Observações dos Voos', blank=True, default='')
    # REGRA DE BAGAGEM do roteiro, estruturada — quantas malas despachadas e de
    # mão, com peso e medida de cada uma. Vinha escrita à mão na observação dos
    # voos, onde cada roteiro dizia de um jeito e nada podia ser somado, checado
    # ou repetido no PDF sem alguém reescrever.
    #
    # {'despachadas': {...}, 'mao': {...}, 'observacao': ''} — cada mala com
    # quantidade, peso_kg e a MEDIDA, que vem nos dois formatos que as companhias
    # usam: 'lados' (55 × 35 × 25 cm) ou 'soma' (a soma dos três lados, 158 cm).
    # Ver `utils/bagagem.js` no front, que é quem formata isso para gente ler.
    baggage             = models.JSONField('Bagagem', default=dict, blank=True)
    hotel_notes         = models.TextField('Observações dos Hotéis', blank=True, default='')
    accommodation_notes = models.TextField('Observações dos Valores', blank=True, default='')
    terrestre_notes     = models.TextField('Observações do Terrestre', blank=True, default='')
    boat_notes          = models.TextField('Observações do Barco', blank=True, default='')

    # Observações internas do roteiro (lembretes/pendências da equipe — não é
    # conteúdo do roteiro em si).
    notes              = models.TextField('Observações', blank=True, default='')

    # Mapa do roteiro (Google My Maps): o usuário cola o link/iframe de compartilhar;
    # o site mostra o mapa embutido. Guarda o texto cru (pode ser o <iframe> inteiro
    # ou só a URL) — a URL do src é extraída na exibição.
    map_embed_url      = models.TextField('Mapa (link/embed do Google My Maps)', blank=True, default='')

    # ── Aparência do MAPA NATIVO (vale para a prévia e para o site) ──────────
    # Antes o estilo era só uma preferência local de quem editava; agora é do
    # ROTEIRO, senão o site não teria como saber com que cara publicar o mapa.
    MAP_STYLE_CHOICES = [
        ('claro',     'Claro'),
        ('colorido',  'Colorido'),
        ('satelite',  'Satélite'),
        ('ilustrado', 'Ilustrado (países pintados)'),
    ]
    map_style           = models.CharField('Estilo do mapa', max_length=20, choices=MAP_STYLE_CHOICES,
                                            blank=True, default='')          # vazio = claro
    # Cores do estilo ILUSTRADO (vazias = padrão do estilo). São DUAS paletas: o
    # sistema tem tema claro e escuro, e a mesma cor não serve para os dois — quem
    # monta o roteiro escolhe como o mapa fica em cada tema.
    map_land_color      = models.CharField('Cor dos países (tema claro)', max_length=20, blank=True, default='')
    map_water_color     = models.CharField('Cor do mar (tema claro)', max_length=20, blank=True, default='')
    map_highlight_color = models.CharField('Cor dos países destacados (tema claro)', max_length=20, blank=True, default='')
    map_land_color_dark      = models.CharField('Cor dos países (tema escuro)', max_length=20, blank=True, default='')
    map_water_color_dark     = models.CharField('Cor do mar (tema escuro)', max_length=20, blank=True, default='')
    map_highlight_color_dark = models.CharField('Cor dos países destacados (tema escuro)', max_length=20, blank=True, default='')
    # Controle fino de quem aparece destacado / com estados, ALÉM dos países do
    # roteiro: listas de ISO alfa-2 (ex.: ['FR', 'PT']).
    # Opacidade do destaque (0–100). Vazio = padrão do estilo: 100% no ilustrado
    # (o país é pintado) e 30% sobre os mapas de imagem (véu, deixando ver o mapa).
    map_highlight_opacity = models.PositiveSmallIntegerField('Opacidade do destaque (%)',
                                                             null=True, blank=True)
    map_extra_countries = models.JSONField('Países destacados a mais', blank=True, default=list)
    # Vazio = usa os países destacados (roteiro + extras).
    map_state_countries = models.JSONField('Países com estados desenhados', blank=True, default=list)
    # O que desenhar no mapa ilustrado (o usuário liga/desliga).
    map_show_borders     = models.BooleanField('Mostrar o contorno dos países', default=True)
    # Rótulos/limites que vêm PRONTOS nos mapas de tile (Claro/Colorido/Satélite):
    # nomes de país, cidade, estado etc. Desligado, o mapa fica limpo e valem só
    # os nomes que o sistema desenha.
    map_show_tile_labels = models.BooleanField('Mostrar os nomes do provedor do mapa', default=True)
    map_show_country_names = models.BooleanField('Mostrar o nome dos países', default=False)
    map_show_states      = models.BooleanField('Mostrar a divisão dos estados', default=False)
    map_show_state_names = models.BooleanField('Mostrar o nome dos estados', default=False)
    # Trecho de VOLTA: liga a linha do último ponto de volta ao primeiro. Quase
    # toda viagem termina onde começou, mas nem todo mapa deve mostrar isso (num
    # roteiro que segue em frente, a linha de volta seria mentira). Desligado por
    # padrão para não inventar um trecho que ninguém pediu. O estilo/cor/ícone
    # desse trecho saem do ÚLTIMO ponto, que hoje não usa esses campos por não
    # ter um "próximo".
    map_close_route      = models.BooleanField('Ligar o último ponto ao primeiro', default=False)

    # Vínculo vivo com templates (por campo): _template = template de origem;
    # _template_linked = se True, editar o template nas Configurações reaplica o
    # texto aqui. Editar o texto à mão desliga o vínculo (feito no frontend).
    info_general_template           = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_general_template_linked    = models.BooleanField(default=False)
    info_included_template          = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_included_template_linked   = models.BooleanField(default=False)
    info_not_included_template      = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_not_included_template_linked = models.BooleanField(default=False)
    info_optionals_template         = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_optionals_template_linked  = models.BooleanField(default=False)
    info_documents_template         = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_documents_template_linked  = models.BooleanField(default=False)
    info_insurance_template         = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_insurance_template_linked  = models.BooleanField(default=False)
    info_extras_template            = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_extras_template_linked     = models.BooleanField(default=False)
    info_lamina_template            = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_lamina_template_linked     = models.BooleanField(default=False)
    info_weather_template              = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_weather_template_linked       = models.BooleanField(default=False)
    info_what_to_bring_template        = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    info_what_to_bring_template_linked = models.BooleanField(default=False)
    flight_notes_template           = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    flight_notes_template_linked    = models.BooleanField(default=False)
    hotel_notes_template            = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    hotel_notes_template_linked     = models.BooleanField(default=False)
    accommodation_notes_template        = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    accommodation_notes_template_linked = models.BooleanField(default=False)
    terrestre_notes_template        = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    terrestre_notes_template_linked = models.BooleanField(default=False)
    boat_notes_template             = models.ForeignKey('ItineraryFieldTemplate', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    boat_notes_template_linked      = models.BooleanField(default=False)

    # Rascunho (autosalvo / não finalizado) vs Ativo. A lista mostra só ativos;
    # rascunhos aparecem num popup à parte. 'Salvar' no detalhe finaliza (ativo).
    STATUS_CHOICES = [('rascunho', 'Rascunho'), ('ativo', 'Ativo')]
    status      = models.CharField('Status', max_length=20, choices=STATUS_CHOICES, default='ativo', db_index=True)
    # Visibilidade pública, independente de rascunho/ativo: só publicado fica visível
    # ao público. Um roteiro finalizado nasce "não publicado" até ser publicado.
    is_published = models.BooleanField('Publicado (visível ao público)', default=False, db_index=True)
    # Versionamento público: ao publicar, tira-se uma FOTO do estado completo do
    # roteiro (published_data) — é ISSO que o site público mostra. Editar e salvar
    # altera só a cópia de trabalho; o site continua na foto até publicar de novo.
    published_data          = models.JSONField('Foto publicada', null=True, blank=True, default=None, encoder=DjangoJSONEncoder)
    published_at            = models.DateTimeField('Publicado em', null=True, blank=True)
    has_unpublished_changes = models.BooleanField('Alterações não publicadas', default=False)

    # Visibilidade em 3 estados exclusivos (fonte da verdade do acesso):
    #   public   → visível ao público E a TODAS as agências (podem contratar). ⇔ is_published=True
    #   unlisted → só a operadora (interno). ⇔ is_published=False, sem agências
    #   agencies → EXCLUSIVO: só as agências em shared_agencies veem/contratam (não editam).
    # is_published é mantido em sincronia (public ⇔ is_published) p/ os leitores existentes.
    VISIBILITY_CHOICES = [('public', 'Público'), ('unlisted', 'Não listado'), ('agencies', 'Exclusivo para agências')]
    visibility = models.CharField('Visibilidade', max_length=12, choices=VISIBILITY_CHOICES, default='unlisted', db_index=True)
    shared_agencies = models.ManyToManyField('agencies.Agency', blank=True, related_name='shared_itineraries', verbose_name='Agências com acesso (exclusivo)')

    # Quem criou o roteiro — usado para deixar os RASCUNHOS privados do criador.
    created_by  = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='itineraries_created')
    created_at  = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at  = models.DateTimeField('Atualizado em', auto_now=True)

    is_deleted  = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at  = models.DateTimeField('Excluído em', null=True, blank=True)
    # Ordem manual (arrastar na listagem) — vai alimentar a ordem do site público.
    order       = models.PositiveIntegerField('Ordem', default=0, db_index=True)
    # Ordem do SITE (vitrine): computada por regras (próprios primeiro → data de
    # início) em SystemSettings; `pinned_position` FIXA um roteiro numa posição
    # (1-based) que sobrepõe a regra. null = automático (flui pelas regras). Ver
    # itineraries/views.py::compute_site_order + a página "Reordenar roteiros".
    pinned_position = models.PositiveIntegerField('Posição fixada (ordem do site)', null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = 'Roteiro'
        verbose_name_plural = 'Roteiros'
        ordering = ['order', '-created_at']

    def __str__(self):
        return self.name

    @staticmethod
    def _compose_slug(name, start_date, end_date):
        parts = [name or '']
        if start_date and end_date:
            parts.append(f'{start_date.strftime("%d-%m-%Y")}-a-{end_date.strftime("%d-%m-%Y")}')
        return slugify('-'.join(parts))

    def _base_slug(self):
        return self._compose_slug(self.name, self.start_date, self.end_date)

    def save(self, *args, **kwargs):
        # O NOME DO ROTEIRO É MAIÚSCULO (Fred, 23/09/2026). É assim que ele
        # aparece em tudo o que sai da casa — lista, contrato, PDF, voucher,
        # etiqueta —, e uniformizar na TELA deixaria de fora quem grava por
        # outro caminho: a importação, o "montar com IA", a duplicação, a API.
        # Aqui é o único lugar por onde todos passam.
        #
        # O SLUG NÃO MUDA com isto: `slugify` já minúscula tudo, então
        # "China Imperial" e "CHINA IMPERIAL" dão o mesmo endereço — nenhuma URL
        # pública quebra ao normalizar os nomes antigos.
        if self.name:
            self.name = self.name.strip().upper()

        # TODO ITEM DE LISTA TEM id (Fred, 24/09/2026). O id liga o item do
        # "Opcionais" ao custo que o precifica (Valores › Opcionais) e ao trecho
        # anexado no Dia a Dia. Quem escreve pela tela sempre teve; quem escreve
        # de fora — a importação com IA, um template antigo, a duplicação — não,
        # e aí a aba Opcionais dos Valores nem aparecia: não havia opcional que
        # um custo pudesse apontar. Aqui, como no nome acima, é o único lugar por
        # onde todos passam. Item que já tem id mantém o dele (trocá-lo a cada
        # gravação faria o custo ligado perder o alvo).
        for campo in CAMPOS_DE_LISTA:
            atual = getattr(self, campo, '') or ''
            if atual:
                com_id = garantir_ids(atual)
                if com_id != atual:
                    setattr(self, campo, com_id)

        # O slug segue o título + as datas AUTOMATICAMENTE — mas só enquanto não
        # for personalizado. Regenera quando: (a) não há slug; ou (b) o nome/datas
        # mudaram, o usuário NÃO enviou um slug diferente, e o slug antigo ainda
        # era o automático (não um slug próprio que o usuário fixou).
        regenerate = not self.slug
        if not regenerate and self.pk:
            old = Itinerary.objects.filter(pk=self.pk).only('name', 'start_date', 'end_date', 'slug').first()
            if old:
                changed = (old.name != self.name
                           or old.start_date != self.start_date
                           or old.end_date != self.end_date)
                user_kept_slug = (self.slug == old.slug)
                old_base = self._compose_slug(old.name, old.start_date, old.end_date)
                old_was_auto = bool(old_base) and (
                    old.slug == old_base or re.fullmatch(rf'{re.escape(old_base)}-\d+', old.slug))
                if changed and user_kept_slug and old_was_auto:
                    regenerate = True
        if regenerate:
            base = self._base_slug()
            if base:
                slug = base
                i = 2
                while Itinerary.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                    slug = f'{base}-{i}'
                    i += 1
                self.slug = slug
        super().save(*args, **kwargs)


class ItineraryAccommodationLine(models.Model):
    """Tabela de preços de acomodação do Roteiro — valor por pessoa e taxas de
    cada tipo de acomodação, na moeda base do roteiro. São puxados automaticamente
    para o contrato quando o roteiro é selecionado."""
    itinerary          = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='accommodation_lines')
    accommodation_type = models.ForeignKey('config_api.ConfigAccommodation', null=True, blank=True,
                                            on_delete=models.SET_NULL, related_name='+', verbose_name='Tipo de acomodação')
    # Cabine de navio (representante do grupo categoria+capacidade). Uma linha é OU
    # hotel (accommodation_type) OU cabine (ship_cabin). O rótulo/capacidade ficam
    # denormalizados para sobreviver a renome/exclusão e alimentar contrato/PDF.
    ship_cabin          = models.ForeignKey('config_api.ConfigShipCabin', null=True, blank=True,
                                             on_delete=models.SET_NULL, related_name='+', verbose_name='Cabine (grupo)')
    accommodation_label = models.CharField('Rótulo da acomodação', max_length=200, blank=True, default='')
    capacity            = models.PositiveIntegerField('Capacidade', null=True, blank=True)
    # Ponto de partida ao qual este preço pertence (o valor muda conforme a saída).
    # Um dos dois, ou nenhum (lista "geral" quando o roteiro não tem Voo/Terrestre).
    flight_departure    = models.ForeignKey('ItineraryDeparture', null=True, blank=True,
                                             on_delete=models.CASCADE, related_name='accommodation_lines',
                                             verbose_name='Partida (aéreo)')
    terrestre_departure = models.ForeignKey('ItineraryTerrestreDeparture', null=True, blank=True,
                                             on_delete=models.CASCADE, related_name='accommodation_lines',
                                             verbose_name='Partida (terrestre)')
    value_per_person   = models.DecimalField('Valor por pessoa', max_digits=12, decimal_places=2, default=0)
    taxes              = models.DecimalField('Taxas', max_digits=12, decimal_places=2, default=0)
    order              = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order']
        verbose_name = 'Linha de acomodação'
        verbose_name_plural = 'Linhas de acomodação'

    def __str__(self):
        return f'{self.accommodation_type} ({self.value_per_person})'


class ItineraryDocumentFolder(models.Model):
    """Pasta para organizar os documentos do roteiro (aba Observações). Pastas
    podem ser aninhadas (parent aponta para outra pasta do mesmo roteiro).
    Excluir uma pasta remove suas subpastas e documentos (CASCADE)."""
    itinerary  = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='document_folders')
    parent     = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    name       = models.CharField('Nome', max_length=200)
    owner      = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='itinerary_document_folders')
    order      = models.PositiveIntegerField('Ordem', default=0)
    created_at = models.DateTimeField('Criado em', auto_now_add=True)

    class Meta:
        ordering = ['order', 'name', 'id']
        verbose_name = 'Pasta de documentos do roteiro'
        verbose_name_plural = 'Pastas de documentos do roteiro'

    def __str__(self):
        return self.name


class ItineraryDocument(models.Model):
    """Documento anexado a um roteiro (painel lateral da aba Observações): um
    arquivo (Office/PDF editável no navegador, foto, e-mail, ou qualquer arquivo)
    ou apenas um link externo (abre em nova aba). Pode ficar dentro de uma pasta."""
    itinerary  = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='documents')
    folder     = models.ForeignKey(ItineraryDocumentFolder, null=True, blank=True, on_delete=models.CASCADE, related_name='documents')
    # Quem enviou/criou o documento — permite "ver/editar só os próprios".
    owner      = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='itinerary_documents')
    name       = models.CharField('Nome', max_length=255, blank=True)
    file       = models.FileField('Arquivo', upload_to=secure_itinerary_document_path, null=True, blank=True)
    url        = models.URLField('Link externo', max_length=1000, blank=True)
    order      = models.PositiveIntegerField('Ordem', default=0)
    # Muda a cada salvamento vindo do OnlyOffice → invalida o cache do editor.
    edit_key   = models.CharField(max_length=40, blank=True, default='')
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Documento do roteiro'
        verbose_name_plural = 'Documentos do roteiro'

    def __str__(self):
        return self.name or (self.file.name if self.file else self.url)


class ItineraryDraft(models.Model):
    """Rascunho de AUTOSAVE das edições de um roteiro, POR USUÁRIO. Enquanto o
    usuário edita, as mudanças ficam aqui (não tocam no roteiro real nem na foto
    publicada). Só quando ele clica em Salvar é que vão para o registro. Um
    rascunho por (roteiro, usuário) — dá pra retomar de onde parou ou descartar."""
    itinerary  = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='drafts')
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='itinerary_drafts')
    data       = models.JSONField('Dados do rascunho', default=dict, blank=True, encoder=DjangoJSONEncoder)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        unique_together = [('itinerary', 'user')]
        verbose_name = 'Rascunho de roteiro'
        verbose_name_plural = 'Rascunhos de roteiro'


class ItineraryDay(models.Model):
    """Roteiro dia-a-dia (estrutura repetível migrada do WordPress). Cada linha é
    um dia do itinerário. Substitui o que no WordPress seria um bloco/JSON repetido,
    por uma child table indexável e consultável."""
    itinerary   = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='days')
    day_number  = models.PositiveIntegerField('Dia nº', validators=[MinValueValidator(1)])
    title       = models.CharField('Título', max_length=300, blank=True)
    # O QUE ESTE DIA TEM DE ESPECIAL: "Dia do parque", "Show noturno", "Dia
    # livre" — quantos couberem. São a isca da página do roteiro: viram pílulas
    # que levam direto a este dia. O texto longo continua na descrição.
    #
    # Lista de TEXTOS do próprio dia, sem cadastro por trás: eles nascem da
    # viagem que se está montando ("Dia do parque" só existe porque este roteiro
    # passa num parque) e obrigar a cadastrar antes de escrever é atravancar
    # quem está no meio do trabalho. Mesma escolha das atrações de um navio.
    highlights  = models.JSONField('Destaques do dia', default=list, blank=True)
    description = models.TextField('Descrição', blank=True)
    city        = models.ForeignKey('config_api.ConfigCity', null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name='+', verbose_name='Cidade do dia')
    order       = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'day_number']
        verbose_name = 'Dia do roteiro'
        verbose_name_plural = 'Dias do roteiro'
        constraints = [
            models.UniqueConstraint(fields=['itinerary', 'day_number'], name='uniq_itinerary_day_number'),
        ]
        indexes = [
            models.Index(fields=['itinerary', 'order'], name='idx_itinday_itin_order'),
        ]

    def __str__(self):
        return f'{self.itinerary_id} · Dia {self.day_number}'


class ItineraryMapPoint(models.Model):
    """Ponto do MAPA NATIVO do roteiro. Substitui o embed do Google My Maps: o
    usuário marca os lugares aqui dentro (clicando no mapa Leaflet), com título,
    descrição e uma foto. Cada ponto vira um marcador; no site/prévia, passar o
    mouse mostra um card com a foto e a descrição. Gerenciado por ações imediatas
    (criar/editar/excluir/reordenar/foto), igual às imagens — assim o ponto já
    nasce com id e a foto sobe na hora. Entra no published_data via serializer."""
    itinerary   = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='map_points')
    title       = models.CharField('Título', max_length=200, blank=True, default='')
    description = models.TextField('Descrição', blank=True, default='')
    latitude    = models.FloatField('Latitude', validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude   = models.FloatField('Longitude', validators=[MinValueValidator(-180), MaxValueValidator(180)])
    # Foto do lugar (opcional). FileField no mesmo storage/pasta das imagens do
    # roteiro — carregada no front pela função central de mídia (media.js).
    image       = models.FileField('Foto', upload_to=secure_itinerary_image_path,
                                   storage=public_media_storage, blank=True, null=True)
    # Cor opcional do marcador (hex) — deixa o mapa organizado por região/tema.
    color       = models.CharField('Cor do marcador', max_length=20, blank=True, default='')
    # Ícone do pino (nome na biblioteca de ícones do front). Vazio = mostra o
    # NÚMERO da ordem do ponto (padrão).
    icon        = models.CharField('Ícone do marcador', max_length=64, blank=True, default='')
    # ── TRECHO até o PRÓXIMO ponto (a linha que sai daqui) ───────────────────
    # Ficam no ponto de PARTIDA (e não numa tabela de ligação) porque o percurso é
    # a própria ordem dos pontos: reordenar leva o trecho junto, sem órfãos. No
    # último ponto estes campos são ignorados.
    LEG_STYLE_CHOICES = [
        ('dashed', 'Tracejada'),
        ('solid',  'Contínua'),
        ('dotted', 'Pontilhada'),
        ('none',   'Sem linha'),     # os pontos ficam soltos, sem ligação desenhada
    ]
    leg_style   = models.CharField('Estilo da linha', max_length=10, choices=LEG_STYLE_CHOICES,
                                    blank=True, default='')      # vazio = tracejada (padrão)
    leg_color   = models.CharField('Cor da linha', max_length=20, blank=True, default='')
    # Ícone no meio da linha (ex.: avião/ônibus/navio). Vazio = só a linha.
    leg_icon    = models.CharField('Ícone do trecho', max_length=64, blank=True, default='')
    # Texto que aparece ao passar o mouse no ícone (ex.: "Deslocamento de barco").
    leg_label   = models.CharField('Descrição do trecho', max_length=120, blank=True, default='')
    # ── A VOLTA a uma cidade que JÁ ESTÁ no mapa ─────────────────────────────
    # Roteiro real vai e volta: sai de Porto Alegre, dorme em Santa Catarina,
    # VOLTA para Porto Alegre e de lá segue viagem. Sem isto, a única saída era
    # marcar Porto Alegre duas vezes — e no site a cidade aparecia repetida, com
    # duas fotos e duas descrições da mesma coisa.
    # Preenchido, quer dizer: "saindo daqui, o percurso volta para aquele ponto,
    # e a viagem continua DE LÁ". O trecho seguinte parte do ponto de volta.
    # Só aponta para um ponto ANTERIOR (é volta, não salto adiante) e do mesmo
    # roteiro; apagar o ponto de destino desfaz a volta (SET_NULL) em vez de
    # levar o ponto junto.
    leg_return_to = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='+', verbose_name='Volta para o ponto')
    # A VOLTA TEM APARÊNCIA PRÓPRIA. Ela e a saída de lá são DUAS viagens
    # diferentes — voltar de avião e seguir de ônibus é o caso comum —, então
    # cada uma tem o seu estilo, cor, ícone e explicação. Dividindo os campos
    # `leg_*` com a outra metade, escolher o avião na volta punha um avião nas
    # duas linhas. Os `leg_*` acima continuam sendo os da linha que SEGUE.
    return_leg_style = models.CharField('Estilo da linha de volta', max_length=10,
                                         choices=LEG_STYLE_CHOICES, blank=True, default='')
    return_leg_color = models.CharField('Cor da linha de volta', max_length=20, blank=True, default='')
    return_leg_icon  = models.CharField('Ícone da volta', max_length=64, blank=True, default='')
    return_leg_label = models.CharField('Descrição da volta', max_length=120, blank=True, default='')
    order       = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Ponto do mapa'
        verbose_name_plural = 'Pontos do mapa'
        indexes = [
            models.Index(fields=['itinerary', 'order'], name='idx_itinmap_itin_order'),
        ]

    def __str__(self):
        return f'{self.itinerary_id} · {self.title or "ponto"}'


class ItineraryImage(models.Model):
    """Imagens do roteiro. `kind` categoriza: galeria (carrossel), capa (pode ter
    várias), lâmina do bloqueio e lâmina do bloqueio promocional. Imagens de um DIA
    do dia-a-dia têm `day` preenchido (kind fica como 'gallery')."""
    KIND_CHOICES = [
        ('gallery',        'Galeria'),
        ('cover',          'Capa'),
        # Vídeo dos ANEXOS (só aceita vídeo). O vídeo também pode ficar na galeria
        # comum ('gallery'). Na tela, 'video' e 'blocking' são um card só —
        # "Anexos" — com uma fila de posições só (views.SECAO_DO_KIND); no banco
        # seguem separados porque o site lê galeria/vídeo por eles.
        ('video',          'Vídeo'),
        # Lâminas do bloqueio: pode ter várias, ordenadas; a primeira (menor
        # `order`) entre as lâminas é a padrão que o sistema usa.
        ('blocking',       'Lâmina do Bloqueio'),
    ]
    # itinerary pode ser nulo: imagens do BANCO GERAL (enviadas pela aba Galeria)
    # não pertencem a nenhum roteiro; ficam soltas e reutilizáveis.
    itinerary = models.ForeignKey(Itinerary, null=True, blank=True, on_delete=models.CASCADE, related_name='images')
    # Imagem da GALERIA do roteiro (day nulo) OU de um DIA específico do dia-a-dia
    # (day preenchido). Reusa a mesma tabela/upload, sem child table extra.
    day       = models.ForeignKey('ItineraryDay', null=True, blank=True, on_delete=models.CASCADE, related_name='images')
    # Foto de um PONTO DO MAPA (mesma ideia do `day`): reusa a tabela/upload e todo
    # o fluxo padrão de imagem (seletor da galeria, catalogar, lightbox). Imagem com
    # `map_point` NÃO aparece nas seções de imagem do roteiro (capa/galeria/lâmina).
    map_point = models.ForeignKey('ItineraryMapPoint', null=True, blank=True, on_delete=models.CASCADE,
                                  related_name='photos', verbose_name='Ponto do mapa')
    # De qual imagem da galeria esta aqui foi copiada. É o que permite saber
    # QUANTOS roteiros já usaram uma foto — critério de escolha da foto
    # automática do ponto do mapa. Cópia de cópia aponta para a raiz.
    source    = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='copies', verbose_name='Copiada de')
    # FileField (não ImageField) pra aceitar também VÍDEO na galeria. O tipo é
    # validado na action de upload (imagem: jpg/png; vídeo: mp4/webm/mov/…).
    image     = models.FileField('Arquivo (imagem/vídeo)', upload_to=secure_itinerary_image_path, storage=public_media_storage)
    caption   = models.CharField('Legenda', max_length=300, blank=True)
    # FIXA (anexos: lâmina ou vídeo): fica no ar SEMPRE — a não ser nos dias em
    # que uma promoção no ar pede para esconder as fixas daquele tipo. Desligada,
    # o anexo fica GUARDADO: só aparece nas promoções em que estiver
    # (`ItineraryPromotion.images`). É o que deixa usar uma lâmina numa campanha,
    # guardá-la e reutilizá-la depois, ou torná-la fixa. Regra em
    # `itineraries/laminaDoRoteiro.py`. `db_default`: servidor com código anterior
    # insere sem a coluna e o NOT NULL não derruba o upload.
    is_fixed = models.BooleanField('Fixa (no ar sempre)', default=True, db_default=True)
    # VIGÊNCIA da fixa: de quando até quando ela fica no ar sozinha (pontas
    # opcionais e inclusivas). Sem datas = sempre; só `live_from` = entra naquele
    # dia e fica; só `live_until` = sai depois daquele dia; as duas = só naquele
    # período (um evento). Fora da vigência ela não aparece — a não ser por uma
    # promoção em que esteja.
    live_from  = models.DateField('No ar a partir de', null=True, blank=True)
    live_until = models.DateField('No ar até (inclusive)', null=True, blank=True)
    # LEGADO (até 14/09/2026 a promoção morava no próprio anexo, uma por anexo).
    # Migrados para `ItineraryPromotion` na 0156; nada mais lê nem grava. Ficam
    # até uma migração futura apagá-los — apagar agora quebraria a leitura de
    # imagem em servidor ainda com o código anterior.
    promo_from          = models.DateField('(legado) Promocional a partir de', null=True, blank=True)
    promo_until         = models.DateField('(legado) Promocional até', null=True, blank=True)
    promo_label         = models.CharField('(legado) Nome da promoção', max_length=60, blank=True, default='', db_default='')
    promo_hides_laminas = models.BooleanField('(legado) Esconde lâminas', default=True, db_default=True)
    promo_hides_videos  = models.BooleanField('(legado) Esconde vídeos', default=False, db_default=False)
    # Tipo de conteúdo: paisagem (tem lugar), objeto (texto livre) ou lâmina (nada).
    SUBJECT_CHOICES = [
        ('landscape', 'Paisagem'),
        ('object',    'Objeto'),
        ('lamina',    'Lâmina'),
    ]
    subject_type = models.CharField('Tipo de conteúdo', max_length=12, choices=SUBJECT_CHOICES, blank=True, default='')
    # Geolocalização (só faz sentido para 'paisagem'), preenchível de forma FLEXÍVEL:
    # cidade (define país+continente), OU só país (continente derivado), OU só
    # continente. O campo `continent` guarda a escolha manual/derivada; a cidade e o
    # país continuam derivando o continente quando presentes.
    city      = models.ForeignKey('config_api.ConfigCity', null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='+', verbose_name='Cidade')
    country   = models.ForeignKey('config_api.ConfigCountry', null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='+', verbose_name='País')
    continent = models.ForeignKey('config_api.ConfigContinent', null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='+', verbose_name='Continente')
    kind      = models.CharField('Tipo', max_length=20, choices=KIND_CHOICES, default='gallery')
    order     = models.PositiveIntegerField('Ordem', default=0)
    # ── O LUGAR DA LOGO DA AGÊNCIA NA LÂMINA ──────────────────────────────────
    # Pedido do Fred (02/10/2026): *"quando eu enviar uma lâmina, abre uma
    # página pra eu posicionar um quadrado — é onde a logo da agência vai ficar.
    # Daí eu gero a lâmina com a logo da agência que eu escolher, e isso também
    # vai ser usado no site"*.
    #
    # É UM LUGAR GUARDADO, NÃO UMA LOGO QUEIMADA: a mesma arte serve para
    # duzentas agências, e gravar uma imagem por agência seria duzentos arquivos
    # para manter e um deles sempre desatualizado quando a agência trocasse de
    # logo. Aqui fica só o retângulo; quem compõe é quem entrega (hoje o
    # download da lâmina, amanhã o site).
    #
    # Em FRAÇÕES da arte (0..1), nunca em pixels: a mesma marcação vale para o
    # arquivo original, para a miniatura e para qualquer tamanho que o site peça
    # — é a mesma escolha do recorte do documento (`core/recorte.py`).
    # `{'x','y','w','h'}` com x/y no CANTO superior esquerdo. Vazio = esta
    # lâmina não tem lugar para logo, e sai como está.
    logo_slot = models.JSONField('Lugar da logo da agência', default=dict, blank=True, db_default={})
    # Cor dominante (hex) + faixa de cor nomeada, para o filtro por cor na Galeria.
    dominant_color = models.CharField('Cor dominante', max_length=7, blank=True, default='')
    color_bucket   = models.CharField('Faixa de cor', max_length=12, blank=True, default='', db_index=True)
    created_at = models.DateTimeField('Criado em', auto_now_add=True, null=True)

    # ── Processamento de VÍDEO ────────────────────────────────────────────────
    # `image` guarda SEMPRE os bytes ORIGINAIS enviados (integridade preservada).
    # Para vídeos, geramos uma versão NORMALIZADA (H.264/faststart, tocável no
    # navegador) + uma THUMBNAIL real. Imagens não usam estes campos (status='ready').
    STATUS_CHOICES = [
        ('pending',    'Na fila'),
        ('processing', 'Processando'),
        ('ready',      'Pronto'),
        ('failed',     'Falhou'),
    ]
    status          = models.CharField('Status do processamento', max_length=12,
                                       choices=STATUS_CHOICES, default='ready', db_index=True)
    # Progresso real (etapa + % 0-100 + heartbeat + ETA) para a barra da interface.
    STAGE_CHOICES = [
        ('queued',                'Na fila'),
        ('probing',               'Analisando o arquivo'),
        ('transcoding',           'Convertendo (MP4)'),
        ('validating',            'Verificando (MP4)'),
        ('transcoding_webm',      'Convertendo (WebM)'),
        ('validating_webm',       'Verificando (WebM)'),
        ('generating_thumbnail',  'Gerando capa'),
        ('finalizing',            'Finalizando'),
        ('completed',             'Concluído'),
        ('failed',                'Falhou'),
    ]
    processing_stage    = models.CharField('Etapa', max_length=24, choices=STAGE_CHOICES,
                                           default='queued', blank=True)
    processing_progress = models.FloatField('Progresso (%)', default=0)
    processing_heartbeat_at = models.DateTimeField('Último sinal de vida', null=True, blank=True)
    estimated_remaining_seconds = models.FloatField('Tempo restante estimado (s)', null=True, blank=True)
    processing_speed    = models.FloatField('Velocidade do FFmpeg (x)', null=True, blank=True)
    processing_attempts = models.PositiveIntegerField('Tentativas de processamento', default=0)
    video_normalized = models.FileField('Vídeo normalizado (MP4/H.264)', upload_to=secure_itinerary_video_norm_path,
                                        storage=public_media_storage, null=True, blank=True)
    # Versão WebM (VP9/Opus) — fallback para navegadores/players Linux sem decoder
    # H.264. Gerada ADICIONALMENTE ao MP4; pode faltar (VP9 falhou/desligado) sem
    # impedir a reprodução do MP4.
    video_normalized_webm = models.FileField('Vídeo normalizado (WebM/VP9)', upload_to=secure_itinerary_video_webm_path,
                                             storage=public_media_storage, null=True, blank=True)
    thumbnail       = models.FileField('Miniatura do vídeo', upload_to=secure_itinerary_thumb_path,
                                       storage=public_media_storage, null=True, blank=True)
    # O NOME DO ARQUIVO ENVIADO NÃO É GUARDADO (regra em `core/nomesDeDownload.py`):
    # "WhatsApp Video 2026-01-14.mp4" não diz de qual roteiro é nem o que mostra,
    # e o download monta o nome dos METADADOS (tipo, roteiro, posição, lugar,
    # legenda) — editar a legenda muda o próximo download. O TAMANHO fica: ele é
    # medida do arquivo, não nome, e a tela de processamento o mostra.
    orig_size       = models.BigIntegerField('Tamanho original (bytes)', null=True, blank=True)
    detected_mime   = models.CharField('MIME detectado', max_length=100, blank=True, default='')
    duration        = models.FloatField('Duração (s)', null=True, blank=True)
    width           = models.PositiveIntegerField('Largura', null=True, blank=True)
    height          = models.PositiveIntegerField('Altura', null=True, blank=True)
    codec           = models.CharField('Codec de origem', max_length=40, blank=True, default='')
    error_message   = models.TextField('Mensagem técnica (falha)', blank=True, default='')
    # Falha SÓ da versão WebM (best-effort): o MP4 pode estar OK e o vídeo 'ready'.
    # Vazio = WebM ok ou ainda não tentado. A disponibilidade real é o arquivo existir.
    webm_error      = models.TextField('Falha técnica do WebM', blank=True, default='')
    processing_started_at  = models.DateTimeField('Processamento iniciado em', null=True, blank=True)
    processing_finished_at = models.DateTimeField('Processamento concluído em', null=True, blank=True)

    class Meta:
        ordering = ['order']
        verbose_name = 'Imagem do roteiro'
        verbose_name_plural = 'Imagens do roteiro'
        indexes = [
            models.Index(fields=['itinerary', 'order'], name='idx_itinimg_itin_order'),
        ]

    # Extensões que classificam o arquivo como VÍDEO (mesmo conjunto do front/serializer).
    VIDEO_EXTS = ('.mp4', '.webm', '.mov', '.m4v', '.ogv', '.mkv', '.avi',
                  '.mpeg', '.mpg', '.3gp', '.3g2', '.wmv', '.flv', '.ogg')

    @property
    def is_video(self) -> bool:
        name = (getattr(self.image, 'name', '') or '').lower()
        return name.endswith(self.VIDEO_EXTS)

    def playable_file(self):
        """Arquivo que o player/download deve usar: o normalizado quando pronto,
        senão o original (imagens sempre usam o original)."""
        if self.is_video and self.status == 'ready' and self.video_normalized:
            return self.video_normalized
        return self.image

    def processing_elapsed_seconds(self):
        """Segundos desde o início do processamento (ou até o fim, se concluído)."""
        if not self.processing_started_at:
            return None
        from django.utils import timezone
        end = self.processing_finished_at or timezone.now()
        return max(0.0, (end - self.processing_started_at).total_seconds())

    def __str__(self):
        try:
            rot = self.itinerary.name
        except Exception:
            rot = f'#{self.itinerary_id}'
        return f'Imagem ({self.get_kind_display()}) — {rot}'


class ItineraryPromotion(models.Model):
    """PROMOÇÃO da agenda dos anexos (card Anexos → Agenda).

    Um cadastro próprio, ligado a quantas lâminas e vídeos se quiser — e o mesmo
    anexo pode estar em várias promoções (reutilizar a lâmina da Black Friday no
    Natal). Enquanto a promoção está no ar (`starts_on`..`ends_on`, pontas
    opcionais e inclusivas; as duas vazias = no ar até alguém tirar), os anexos
    dela aparecem e, se ela pedir, fixas somem — todas do tipo (`hides_laminas`,
    `hides_videos`) ou só as escolhidas (`hides_images`) — e voltam sozinhas
    quando ela termina.

    A regra do dia mora em `itineraries/laminaDoRoteiro.py` (espelho no front:
    `utils/laminaQueVale.js`)."""
    itinerary     = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='promotions')
    name          = models.CharField('Nome', max_length=60, blank=True, default='')
    starts_on     = models.DateField('Começa em', null=True, blank=True)
    ends_on       = models.DateField('Termina em (inclusive)', null=True, blank=True)
    hides_laminas = models.BooleanField('Esconde as lâminas fixas', default=False, db_default=False)
    hides_videos  = models.BooleanField('Esconde os vídeos fixos', default=False, db_default=False)
    images        = models.ManyToManyField(ItineraryImage, blank=True, related_name='promotions',
                                           verbose_name='Lâminas e vídeos')
    # Esconder SÓ ESTES anexos enquanto a promoção está no ar (além de, ou em vez
    # de, "todas as fixas" do tipo). Promoção sem `images` que só esconde é uma
    # PAUSA: tira uma lâmina do ar por um tempo.
    hides_images  = models.ManyToManyField(ItineraryImage, blank=True, related_name='hidden_by_promotions',
                                           verbose_name='Esconde estes anexos')
    order         = models.PositiveIntegerField(default=0)
    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Promoção dos anexos'
        verbose_name_plural = 'Promoções dos anexos'

    def __str__(self):
        return self.name or f'Promoção #{self.pk}'


def secure_video_export_path(instance, filename):
    """Caminho do arquivo de EXPORTAÇÃO avançada (nome interno uuid; o nome bonito é
    calculado no download)."""
    ext = os.path.splitext(filename)[1].lower() or '.bin'
    return f"itineraries/exports/{uuid.uuid4().hex}{ext}"


class VideoExport(models.Model):
    """Exportação avançada, sob demanda, de um vídeo da Galeria em outro formato/
    codec/resolução/qualidade. É CACHEADA por `config_hash` (mesma config + vídeo =
    reusa). NÃO substitui o original nem o normalizado padrão. Expira e é limpa."""
    STATUS_CHOICES = [
        ('pending', 'Na fila'), ('processing', 'Processando'),
        ('ready', 'Pronto'), ('failed', 'Falhou'),
    ]
    video       = models.ForeignKey(ItineraryImage, on_delete=models.CASCADE, related_name='exports')
    requested_by = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Config canônica (enums validados no backend) + hash determinístico p/ dedup.
    container    = models.CharField('Contêiner', max_length=8)
    video_codec  = models.CharField('Codec de vídeo', max_length=20)
    audio_codec  = models.CharField('Codec de áudio', max_length=10)
    resolution   = models.CharField('Resolução', max_length=10)
    quality      = models.CharField('Qualidade', max_length=12)
    frame_rate   = models.CharField('Taxa de quadros', max_length=8, default='auto')
    config_hash  = models.CharField('Hash da config', max_length=64, db_index=True)

    status       = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending', db_index=True)
    progress     = models.FloatField('Progresso (%)', default=0)
    stage        = models.CharField('Etapa', max_length=24, blank=True, default='queued')
    estimated_remaining_seconds = models.FloatField('Tempo restante (s)', null=True, blank=True)
    heartbeat_at = models.DateTimeField('Sinal de vida', null=True, blank=True)
    attempts     = models.PositiveIntegerField(default=0)

    file         = models.FileField('Arquivo exportado', upload_to=secure_video_export_path, null=True, blank=True)
    file_size    = models.BigIntegerField('Tamanho (bytes)', null=True, blank=True)
    error        = models.TextField('Falha técnica', blank=True, default='')

    created_at   = models.DateTimeField(auto_now_add=True)
    started_at   = models.DateTimeField(null=True, blank=True)
    finished_at  = models.DateTimeField(null=True, blank=True)
    expires_at   = models.DateTimeField('Expira em', null=True, blank=True, db_index=True)
    last_downloaded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Exportação de vídeo'
        verbose_name_plural = 'Exportações de vídeo'
        indexes = [models.Index(fields=['video', 'config_hash'], name='idx_vexport_video_hash')]

    def config(self):
        return {'container': self.container, 'video_codec': self.video_codec,
                'audio_codec': self.audio_codec, 'resolution': self.resolution,
                'quality': self.quality, 'frame_rate': self.frame_rate or 'auto'}

    def elapsed_seconds(self):
        if not self.started_at:
            return None
        from django.utils import timezone
        end = self.finished_at or timezone.now()
        return max(0.0, (end - self.started_at).total_seconds())

    def __str__(self):
        return f'Export #{self.pk} vídeo #{self.video_id} ({self.container}/{self.video_codec})'


class ItineraryFieldTemplate(models.Model):
    """Template reutilizável para os campos de texto da aba 'Informações do
    Roteiro'. Cada template pertence a UM campo. Ao ser editado nas Configurações,
    reaplica o conteúdo aos roteiros vinculados (vínculo vivo ligado)."""
    FIELD_CHOICES = [
        ('general',      'A experiência'),
        ('included',     'Incluso no Pacote'),
        ('not_included', 'Não Incluso no Pacote'),
        ('optionals',    'Opcionais'),
        ('documents',    'Documentos Necessários'),
        ('insurance',    'Seguros'),
        ('extras',       'Extras'),
        ('lamina',       'Texto informativo da lâmina'),
        ('flights',      'Observações dos Voos'),
        ('hotels',       'Observações dos Hotéis'),
        ('accommodation','Observações dos Valores'),
        ('terrestre',    'Observações do Terrestre'),
        ('boat',         'Observações do Barco'),
        ('weather',       'Clima Previsto'),
        ('what_to_bring', 'O Que Levar'),
    ]
    # field -> (coluna de conteúdo, coluna do FK, coluna do vínculo) no Itinerary.
    FIELD_COLUMNS = {
        'general':      ('info_general',      'info_general_template',      'info_general_template_linked'),
        'included':     ('info_included',     'info_included_template',     'info_included_template_linked'),
        'not_included': ('info_not_included', 'info_not_included_template', 'info_not_included_template_linked'),
        'optionals':    ('info_optionals',    'info_optionals_template',    'info_optionals_template_linked'),
        'documents':    ('info_documents',    'info_documents_template',    'info_documents_template_linked'),
        'insurance':    ('info_insurance',    'info_insurance_template',    'info_insurance_template_linked'),
        'extras':       ('info_extras',       'info_extras_template',       'info_extras_template_linked'),
        'lamina':       ('info_lamina',       'info_lamina_template',       'info_lamina_template_linked'),
        'flights':      ('flight_notes',        'flight_notes_template',        'flight_notes_template_linked'),
        'hotels':       ('hotel_notes',         'hotel_notes_template',         'hotel_notes_template_linked'),
        'accommodation':('accommodation_notes', 'accommodation_notes_template', 'accommodation_notes_template_linked'),
        'terrestre':    ('terrestre_notes',     'terrestre_notes_template',     'terrestre_notes_template_linked'),
        'boat':         ('boat_notes',          'boat_notes_template',          'boat_notes_template_linked'),
        'weather':       ('info_weather', 'info_weather_template', 'info_weather_template_linked'),
        'what_to_bring': ('info_what_to_bring', 'info_what_to_bring_template', 'info_what_to_bring_template_linked'),
    }

    field      = models.CharField('Campo', max_length=20, choices=FIELD_CHOICES, db_index=True)
    name       = models.CharField('Nome do template', max_length=200)
    content    = models.TextField('Conteúdo', blank=True, default='')
    order      = models.PositiveIntegerField('Ordem', default=0)
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        ordering = ['field', 'order', 'name']
        verbose_name = 'Template de campo do roteiro'
        verbose_name_plural = 'Templates de campos do roteiro'

    def __str__(self):
        return f'{self.get_field_display()} · {self.name}'

    def apply_to_linked(self):
        """Reaplica este conteúdo aos roteiros com vínculo vivo ligado a ele."""
        content_col, fk_col, linked_col = self.FIELD_COLUMNS[self.field]
        targets = list(Itinerary.objects.filter(**{fk_col: self, linked_col: True}).values_list('pk', flat=True))
        if not targets:
            return
        from itineraries.listas import CAMPOS_DE_LISTA, mesclar_com_template
        if self.field in CAMPOS_DE_LISTA:
            # Campo de LISTA: o template não substitui a lista do roteiro — ele
            # ocupa o topo e o rodapé, e o que o roteiro escreveu fica no meio.
            # Por isso vai um a um, e não num update em massa.
            for it in Itinerary.objects.filter(pk__in=targets).only('pk', content_col):
                novo = mesclar_com_template(getattr(it, content_col) or '', self.content or '')
                Itinerary.objects.filter(pk=it.pk).update(**{content_col: novo})
        else:
            Itinerary.objects.filter(pk__in=targets).update(**{content_col: self.content})
        # O update em massa burla o signal. Loga a reaplicação em cada roteiro afetado
        # com marcador conciso (o conteúdo do campo é texto longo — logar o diff inteiro
        # seria ruído; o essencial é QUE campo foi reaplicado de QUAL template).
        from audit.tracking import log_event, FIELD_LABELS
        label = FIELD_LABELS.get(content_col, content_col)
        for pk in targets:
            log_event('update', model_name='Itinerary', model_label='Roteiro',
                      object_id=pk, object_repr=f'Roteiro #{pk}',
                      changes={label: {'antes': '(conteúdo anterior)',
                                       'depois': f'reaplicado do template "{self.name}"'}})


class ItineraryDeparture(models.Model):
    """Aeroporto de saída do roteiro (coluna esquerda da aba 'Voo'). Cada roteiro
    aéreo pode ter vários pontos de saída, escolhidos da lista de Aeroportos das
    Configurações."""
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='departures')
    airport   = models.ForeignKey('config_api.Airport', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Aeroporto de saída')
    expected_pax = models.PositiveIntegerField('Passageiros previstos', null=True, blank=True)  # p/ o cálculo de Valores
    # O DESCONTO "SEM O AÉREO" SAIU DAQUI (23/09/2026): virou um valor do
    # ROTEIRO (`Itinerary.without_air_value`). Ele era por saída, e a operadora
    # anuncia um desconto só — repetir o mesmo número em cada aeroporto era
    # trabalho que só criava divergência entre eles.
    order     = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Aeroporto de saída do roteiro'
        verbose_name_plural = 'Aeroportos de saída do roteiro'

    def __str__(self):
        try:
            rot = self.itinerary.name
        except Exception:
            rot = f'#{self.itinerary_id}'
        ap = self.airport.iata_code if self.airport_id and self.airport else 'aeroporto'
        return f'Partida {ap} — {rot}'


class ItineraryFlight(models.Model):
    """Voo (trecho) a partir de um aeroporto de saída — coluna direita da aba 'Voo'.
    Vários voos encadeados formam as conexões/pontes."""
    departure     = models.ForeignKey(ItineraryDeparture, on_delete=models.CASCADE, related_name='flights')
    airline       = models.ForeignKey('config_api.Airline', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Companhia')
    flight_number = models.CharField('Número do voo', max_length=20, blank=True)
    origin        = models.ForeignKey('config_api.Airport', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Origem')
    destination   = models.ForeignKey('config_api.Airport', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Destino')
    departs_at    = models.DateTimeField('Saída', null=True, blank=True)
    arrives_at    = models.DateTimeField('Chegada', null=True, blank=True)
    # QUAL PARTE DA VIAGEM este voo é. Numa fileira só convivem os dois voos da
    # ida (com a escala), o voo interno entre duas cidades do roteiro e os da
    # volta — e quem lê o contrato, o PDF ou o bilhete precisa saber qual é qual.
    #
    # Vazio = ninguém escolheu: aí vale o palpite dos HORÁRIOS (voos que se
    # encostam no tempo são a mesma viagem; um vazio de dias entre eles é outro
    # trecho — ver `utils/trechosDoVoo.js`). Escolha manual manda sobre o palpite.
    LEG_CHOICES = [('ida', 'Ida'), ('interno', 'Trecho interno'), ('volta', 'Volta')]
    leg           = models.CharField('Trecho', max_length=10, choices=LEG_CHOICES, blank=True, default='')
    order         = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Voo do roteiro'
        verbose_name_plural = 'Voos do roteiro'

    def __str__(self):
        o = self.origin.iata_code if self.origin_id and self.origin else '?'
        d = self.destination.iata_code if self.destination_id and self.destination else '?'
        return f'Voo {self.flight_number or "s/nº"} ({o}→{d})'


class ItineraryHotel(models.Model):
    """Hotel reservado do roteiro (aba 'Hotéis')."""
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='hotels')
    # Origem no catálogo global de hotéis (Configurações). Nulo se o hotel foi
    # removido de lá depois; name/city ficam guardados como cópia resiliente.
    config_hotel = models.ForeignKey('config_api.ConfigHotel', null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='+')
    # Vínculo vivo: se True, editar o hotel nas Configurações reaplica nome/
    # cidade/telefone aqui. Editar esses campos à mão desliga (feito no front).
    config_hotel_linked = models.BooleanField(default=True)
    name      = models.CharField('Nome do hotel', max_length=300)
    city      = models.CharField('Cidade', max_length=200, blank=True)
    check_in  = models.DateField('Check-in', null=True, blank=True)
    check_out = models.DateField('Check-out', null=True, blank=True)
    address   = models.CharField('Endereço', max_length=400, blank=True)
    phone     = models.CharField('Telefone', max_length=40, blank=True)
    website   = models.CharField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    # CATEGORIA do hotel em estrelas. Fica no roteiro, e não só no catálogo
    # (`config_api.ConfigHotel`), porque a mesma rede opera unidades de padrões
    # diferentes e o que o site precisa dizer é a estrela DAQUELA estadia.
    # Nulo = não informado; o site simplesmente não desenha estrela nenhuma.
    stars     = models.PositiveSmallIntegerField(
        'Estrelas', null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(5)])
    notes     = models.TextField('Observações', blank=True, default='')
    order     = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Hotel do roteiro'
        verbose_name_plural = 'Hotéis do roteiro'

    def __str__(self):
        return self.name


class ItineraryBoat(models.Model):
    """Navio OU TREM reservado do roteiro (abas 'Navio' e 'Trem'). Espelha o
    hotel, alimentado pelo catálogo de Navios/Trens (Configurações).

    O `kind` diz de qual aba a linha é. Trem e navio funcionam igual — veículo
    com cabines, data de embarque, cabine virando linha de preço — e separar em
    duas tabelas duplicaria também as FKs de preço, contrato e reserva."""
    kind      = models.CharField('Tipo', max_length=10, default='navio', db_index=True)
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='boats')
    config_boat = models.ForeignKey('config_api.ConfigBoat', null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='+')
    # Vínculo vivo: se True, editar o barco nas Configurações reaplica o nome aqui.
    config_boat_linked = models.BooleanField(default=True)
    name      = models.CharField('Nome do barco', max_length=300)
    website   = models.CharField('Site', max_length=2000, blank=True)  # Site cabe inteiro: link de reserva/afiliado com parâmetros passa fácil de 300 caracteres.
    check_in  = models.DateField('Check-in', null=True, blank=True)
    check_out = models.DateField('Check-out', null=True, blank=True)
    order     = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Barco do roteiro'
        verbose_name_plural = 'Barcos do roteiro'

    def __str__(self):
        return self.name


class ItineraryBus(models.Model):
    """O ÔNIBUS do roteiro rodoviário (um só): qual veículo roda, de onde ele sai
    e para onde volta.

    Espelha o `ItineraryBoat` (navio/trem): o cadastro do ônibus mora em
    Configurações (`config_api.BusMap` — ficha, fotos e mapa de assentos) e aqui
    fica a escolha do roteiro. O nome é copiado junto porque um ônibus removido
    do catálogo não pode apagar o que já estava escrito no roteiro.

    A cidade de VOLTA quase sempre é a mesma da saída (o ônibus leva e traz o
    grupo), então a tela preenche uma com a outra — mas são dois campos, porque
    "quase sempre" não é sempre: há roteiro que sobe de ônibus e volta de avião,
    ou que termina em outra cidade.
    """
    # UM ônibus por roteiro: é um veículo que leva o grupo, não uma frota. A
    # regra fica no banco para não depender de a tela lembrar dela.
    itinerary      = models.OneToOneField(Itinerary, on_delete=models.CASCADE, related_name='bus')
    bus_map        = models.ForeignKey('config_api.BusMap', null=True, blank=True,
                                       on_delete=models.SET_NULL, related_name='+')
    name           = models.CharField('Nome do ônibus', max_length=200, blank=True, default='')
    departure_city = models.ForeignKey('config_api.ConfigCity', null=True, blank=True,
                                       on_delete=models.SET_NULL, related_name='+',
                                       verbose_name='Cidade de saída')
    return_city    = models.ForeignKey('config_api.ConfigCity', null=True, blank=True,
                                       on_delete=models.SET_NULL, related_name='+',
                                       verbose_name='Cidade de volta')
    notes          = models.TextField('Observações', blank=True, default='')
    order          = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Ônibus do roteiro'
        verbose_name_plural = 'Ônibus do roteiro'

    def __str__(self):
        return self.name or f'Ônibus #{self.pk}'


class ItineraryTerrestreDeparture(models.Model):
    """Cidade de partida do roteiro (coluna esquerda da aba 'Terrestre').
    Espelha o aeroporto de saída da aba Voo, mas com Cidade."""
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='terrestre_departures')
    city      = models.ForeignKey('config_api.ConfigCity', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Cidade de partida')
    expected_pax = models.PositiveIntegerField('Passageiros previstos', null=True, blank=True)
    order     = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Cidade de partida (terrestre)'
        verbose_name_plural = 'Cidades de partida (terrestre)'

    def __str__(self):
        return f'Cidade de partida #{self.pk}'


class ItineraryTerrestreLeg(models.Model):
    """Trecho terrestre a partir de uma cidade de partida (coluna direita).
    Espelha o voo: empresa, identificação, origem→destino (cidades), horários."""
    departure      = models.ForeignKey(ItineraryTerrestreDeparture, on_delete=models.CASCADE, related_name='legs')
    company        = models.ForeignKey('config_api.ConfigTerrestreCompany', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Empresa')
    service_number = models.CharField('Identificação', max_length=40, blank=True)
    origin         = models.ForeignKey('config_api.ConfigCity', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Origem')
    destination    = models.ForeignKey('config_api.ConfigCity', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Destino')
    departs_at     = models.DateTimeField('Saída', null=True, blank=True)
    arrives_at     = models.DateTimeField('Chegada', null=True, blank=True)
    order          = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Trecho terrestre do roteiro'
        verbose_name_plural = 'Trechos terrestres do roteiro'

    def __str__(self):
        return f'Trecho terrestre {self.service_number or self.pk}'


# ═══════════════════════════════════════════════════════════════════════════
#  MÓDULO DE PRECIFICAÇÃO (aba "Valores") — composição de custos, conversão de
#  moeda, rateio de grupo, margem/markup, preço de venda e simulação.
#  Tudo em Decimal; o cálculo consolidado é feito no backend (pricing.py).
# ═══════════════════════════════════════════════════════════════════════════

class ItineraryPricingConfig(models.Model):
    """Configuração do cálculo de preços do roteiro (1:1). A moeda base fica em
    Itinerary.base_currency; aqui ficam quantidade-base, gratuidades, margem e
    arredondamento."""
    # Descontinuado junto com rounding_mode (ver abaixo).
    ROUNDING_CHOICES = [
        ('none', 'Sem arredondamento'), ('int', 'Inteiro'),
        ('m5', 'Múltiplo de 5'), ('m10', 'Múltiplo de 10'),
        ('m50', 'Múltiplo de 50'), ('m100', 'Múltiplo de 100'), ('custom', 'Personalizado'),
    ]
    # Como a gratuidade entra na conta. São duas situações reais, e elas mudam o
    # custo: ou os pagantes bancam a viagem de quem vai de graça (o normal), ou a
    # gratuidade é cortesia do fornecedor e não custa nada a ninguém.
    # 'individual' existia e não queria dizer nada — virou 'absorbed' na migração
    # 0119, que é o que ele significava na prática.
    FREE_MODE_CHOICES = [
        ('absorbed', 'Pagantes financiam os gratuitos'),
        ('excluded', 'Cortesia do fornecedor (não gera custo)'),
    ]
    # Markup por DIVISÃO: venda = net / fator. O fator é digitado como percentual
    # (80 = fator 0,80) ou como decimal direto (0,80). margin_percent guarda o valor
    # digitado; margin_mode diz se é 'percent' ou 'decimal'.
    MARGIN_MODE_CHOICES = [('percent', 'Percentual'), ('decimal', 'Fator decimal')]

    itinerary   = models.OneToOneField(Itinerary, on_delete=models.CASCADE, related_name='pricing')
    base_pax    = models.PositiveIntegerField('Quantidade-base de passageiros', default=15)
    min_pax     = models.PositiveIntegerField('Quantidade mínima', null=True, blank=True)
    max_pax     = models.PositiveIntegerField('Quantidade máxima estimada', null=True, blank=True)
    # Gratuidades: quem paga são os `base_pax`; os gratuitos VIAJAM além deles.
    # 15 pagantes + 1 gratuito = 16 viajantes, financiados pelos 15 (ver
    # pricing.py::split_pax).
    free_pax    = models.PositiveIntegerField('Passageiros gratuitos', default=0)
    free_mode   = models.CharField('Tratamento dos gratuitos', max_length=12, choices=FREE_MODE_CHOICES, default='absorbed')
    # DESCONTINUADOS (migração 0120). Estes dois arredondavam o PREÇO final do
    # roteiro, e era a regra errada: o preço é o que é — mexer nele muda o que a
    # agência vê e o que o cliente assina. O arredondamento comercial existe só
    # na montagem do parcelamento do contrato, onde a diferença tem para onde ir
    # (a entrada absorve), e o passo dele vem do MODELO DE PAGAMENTO
    # (`config_api.ConfigPaymentPlan.installment_rounding`).
    #
    # As colunas ficam: apagar destruiria o que roteiros antigos gravaram, e o
    # histórico de alterações ainda mostra esses campos. Nada mais as lê.
    rounding_mode  = models.CharField('Arredondamento (descontinuado)', max_length=8,
                                      choices=ROUNDING_CHOICES, default='none',
                                      help_text='Não é mais usado: o preço do roteiro não é arredondado. '
                                                'O arredondamento das parcelas fica no modelo de pagamento.')
    rounding_value = models.DecimalField('Arredondar para múltiplo de (descontinuado)', max_digits=18,
                                         decimal_places=6, null=True, blank=True)
    margin_mode    = models.CharField('Tipo do markup', max_length=8, choices=MARGIN_MODE_CHOICES, default='percent')
    margin_percent = models.DecimalField('Markup (valor)', max_digits=9, decimal_places=4, default=Decimal('80'))
    # Taxa percentual aplicada DEPOIS do markup na aba "Preços finais" (ex.: 1%).
    final_fee_percent = models.DecimalField('Taxa final (%)', max_digits=9, decimal_places=4, default=Decimal('0'))
    min_margin_percent = models.DecimalField('Margem mínima (%)', max_digits=9, decimal_places=4, null=True, blank=True)
    notes       = models.TextField('Observações', blank=True, default='')
    # Valores finais sobrescritos manualmente por combinação (acomodação × saída):
    # { "<chave da combinação>": <valor por pessoa>, ... }. Substitui o valor
    # calculado pelo sistema na aba "Preços finais".
    price_overrides = models.JSONField('Valores finais sobrescritos', default=dict, blank=True)
    # Seleção das acomodações (hotel) que aparecem na aba "Acomodações (contrato)".
    # Lista ordenada de { type, capacity, label, source_capacity } — cada tipo pode
    # PUXAR valor+taxas de uma capacidade com preço diferente da sua (ex.: Triplo que
    # usa o valor do Duplo). Vazio/ausente = comportamento automático (todos os tipos
    # cuja capacidade tem preço, cada um usando a própria). As cabines de navio seguem
    # automáticas. Fonte de verdade da lista que vai para o contrato.
    contract_accommodations = models.JSONField('Acomodações do contrato', default=list, blank=True)
    # Percentuais de reserva por roteiro. null = herda o padrão global
    # (config_api.ReservationSettings). São editados no pop-up de Configuração da
    # aba Valores; o que for definido aqui vale SÓ para este roteiro.
    reserva_online_percent     = models.DecimalField('Reserva online (%)',     max_digits=6, decimal_places=2, null=True, blank=True)
    pagamento_imediato_percent = models.DecimalField('Pagamento imediato (%)', max_digits=6, decimal_places=2, null=True, blank=True)
    reserva_operadora_percent  = models.DecimalField('Reserva exclusiva da operadora (%)', max_digits=6, decimal_places=2, null=True, blank=True)
    reservation_deadline_hours = models.PositiveIntegerField('Prazo da reserva sem pagamento (horas)', null=True, blank=True)
    # (A capacidade à venda NÃO mora mais aqui: vem dos bloqueios de assento —
    #  ver itineraries/capacity.py. O campo manual `seats_for_sale` foi removido.)
    # Financeiro (Custo real): marca que a parte financeira do roteiro está
    # concluída (tudo pago). Usado no Financeiro › Custo real (abas + coluna).
    custo_real_done = models.BooleanField('Custo real concluído', default=False)
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Precificação do roteiro {self.itinerary_id}'

    @classmethod
    def garantir(cls, itinerary):
        """A configuração do cálculo deste roteiro, criando-a se faltar.

        Ela nascia com os PADRÕES DOS VALORES (um singleton de Configurações).
        Esse singleton saiu: quem define como um roteiro novo nasce é o
        ESQUELETO DE VALORES (`core/esqueletoDeValores.py`), que além da
        configuração traz os custos já descritos e a moeda. Aqui ficam só os
        defaults do próprio modelo — o esqueleto grava por cima logo depois.
        Fica num lugar só porque o roteiro nasce por quatro caminhos diferentes
        (abrir a aba Valores, calcular preço, duplicar, importar) e nascer com
        markup diferente conforme o caminho seria impossível de explicar.

        Devolve `(config, criada)`, como o `get_or_create` que ela embrulha.
        """
        return cls.objects.get_or_create(itinerary=itinerary)


class ItineraryCurrencyRate(models.Model):
    """Cotação TRAVADA de uma moeda no roteiro: 1 unidade da moeda = `rate` na
    moeda base. Guardar aqui evita que mudanças no câmbio global alterem roteiros
    antigos silenciosamente."""
    itinerary = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='currency_rates')
    currency  = models.CharField('Moeda', max_length=3)
    rate      = models.DecimalField('1 moeda = X na base', max_digits=18, decimal_places=6, default=Decimal('1'))
    rate_date = models.DateField('Data da cotação', null=True, blank=True)
    source    = models.CharField('Fonte', max_length=120, blank=True, default='')
    locked    = models.BooleanField('Cotação travada', default=True)
    notes     = models.CharField('Observação', max_length=200, blank=True, default='')

    class Meta:
        unique_together = [('itinerary', 'currency')]

    def __str__(self):
        return f'{self.currency} = {self.rate} (roteiro {self.itinerary_id})'


class ItineraryCostItem(models.Model):
    """Item de custo do roteiro. `cost_type` define o rateio: 'per_person' já é por
    passageiro; 'group' é custo fixo do grupo, dividido pela quantidade do rateio."""
    COST_TYPE_CHOICES = [('per_person', 'Por pessoa'), ('group', 'Do grupo')]
    TAX_KIND_CHOICES = [('percent', 'Percentual'), ('fixed', 'Valor fixo')]
    RATEIO_CHOICES = [
        ('base', 'Quantidade-base'), ('custom', 'Quantidade específica'),
        ('departure', 'Passageiros da saída'), ('accommodation', 'Passageiros da acomodação'),
        ('none', 'Sem divisão (informativo)'),
        # O valor é do QUARTO (ou da cabine): cada pessoa paga ÷ ocupação do custo.
        ('room', 'Por quarto (divide pela ocupação)'),
    ]
    # Como o fornecedor apresentou o preço (usado principalmente na hospedagem).
    BASIS_CHOICES = [
        ('per_person', 'Por pessoa (período)'), ('per_person_night', 'Por pessoa/noite'),
        ('per_room', 'Por quarto (período)'), ('per_room_night', 'Por quarto/noite'),
        ('block_total', 'Total do bloqueio'),
    ]
    itinerary    = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='cost_items')
    description  = models.CharField('Descrição', max_length=200)
    # Nome da categoria — vem da lista de "Categorias de custo" das Configurações.
    category     = models.CharField('Categoria', max_length=60, blank=True, default='Outros')
    supplier     = models.CharField('Fornecedor', max_length=160, blank=True, default='')
    cost_type    = models.CharField('Tipo de custo', max_length=12, choices=COST_TYPE_CHOICES, default='per_person')

    currency     = models.CharField('Moeda do item', max_length=3, blank=True, default='')  # ''/None = moeda base
    unit_value   = models.DecimalField('Valor unitário', max_digits=18, decimal_places=6, default=0)
    # Câmbio manual do item: 1 unidade da moeda do item = `exchange_rate` na moeda
    # base (mesma convenção de ItineraryCurrencyRate). None → usa a cotação travada
    # do roteiro (currency_rates). Preenchido quando o operador informa o câmbio
    # que ele mesmo usou na conversão daquele custo.
    exchange_rate = models.DecimalField('Câmbio do item (1 moeda = X base)', max_digits=18, decimal_places=6, null=True, blank=True)
    quantity     = models.DecimalField('Quantidade', max_digits=12, decimal_places=4, default=Decimal('1'))
    basis        = models.CharField('Base do preço', max_length=16, choices=BASIS_CHOICES, default='per_person')
    occupancy    = models.PositiveSmallIntegerField('Ocupação (divisor)', default=1)
    nights       = models.PositiveSmallIntegerField('Noites', default=1)

    # Rateio (para custo do grupo)
    rateio_rule  = models.CharField('Regra de rateio', max_length=14, choices=RATEIO_CHOICES, default='base')
    rateio_qty   = models.PositiveIntegerField('Quantidade do rateio', null=True, blank=True)

    # Escopo
    flight_departure    = models.ForeignKey('ItineraryDeparture', null=True, blank=True, on_delete=models.CASCADE, related_name='cost_items')
    terrestre_departure = models.ForeignKey('ItineraryTerrestreDeparture', null=True, blank=True, on_delete=models.CASCADE, related_name='cost_items')
    accommodation_type  = models.ForeignKey('config_api.ConfigAccommodation', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Escopo por CAPACIDADE da acomodação (nº de pessoas): aplica o custo a todas
    # as acomodações com essa capacidade (ex.: capacidade 2 = duplo casal e duplo
    # twin, que têm o mesmo preço). None = não usa escopo por capacidade.
    accommodation_capacity = models.PositiveSmallIntegerField('Capacidade da acomodação', null=True, blank=True)
    # OPCIONAL (adicional vendido à parte): o custo é de um item da lista
    # "Opcionais" das Informações do Roteiro. Guardado pelo id do item da lista
    # (`data-id` do <li>) e não por FK, porque a lista é HTML — e com o RÓTULO
    # do lado, denormalizado, para o custo sobreviver ao adicional ser renomeado
    # ou apagado, como já acontece com a acomodação. Custo de opcional NÃO entra
    # no preço do pacote: quem compra o pacote não paga por ele.
    optional_id    = models.CharField('Opcional (id do item)', max_length=64, blank=True, default='', db_index=True)
    optional_label = models.CharField('Opcional (nome)', max_length=200, blank=True, default='')

    # "Taxa" (Aplica a › Taxa): NÃO entra no preço net; vira valor separado que
    # alimenta a coluna de Taxas da acomodação. fee_capacities lista as capacidades
    # a que a taxa se aplica (ex.: [1] single, [2] duplo, [1,2] ambos, com o MESMO valor).
    is_fee          = models.BooleanField('É taxa (valor separado)', default=False)
    fee_capacities  = models.JSONField('Capacidades da taxa', default=list, blank=True)
    ship_cabin          = models.ForeignKey('config_api.ConfigShipCabin', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Aéreo: trecho/tipo de voo (voo total, voo do guia…) e classe (econômica, executiva…).
    flight_segment      = models.ForeignKey('config_api.ConfigFlightSegment', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    flight_class        = models.ForeignKey('config_api.ConfigFlightClass', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')

    # Taxa única: percentual (sobre o valor do item) OU valor fixo (na moeda do item).
    tax_kind     = models.CharField('Tipo da taxa', max_length=8, choices=TAX_KIND_CHOICES, default='percent')
    tax_value    = models.DecimalField('Taxa (valor)', max_digits=18, decimal_places=6, default=0)
    # COMO SE CHAMA essa taxa (IOF, ISS, taxa de serviço…). Sem isso, quem olha
    # depois — o financeiro, principalmente — vê "4%" sem saber 4% de quê, e a
    # única saída era abrir o custo e adivinhar pela descrição.
    tax_name     = models.CharField('Nome da taxa', max_length=60, blank=True, default='')

    payment_method = models.CharField('Forma de pagamento', max_length=100, blank=True, default='')
    due_date     = models.DateField('Vencimento', null=True, blank=True)
    # Cronograma de pagamento AO FORNECEDOR deste custo: lista de prazos, cada um
    # com data e percentual (ex.: [{"due_date":"2027-11-30","percent":30,"note":""}]).
    # Independente do parcelamento do CLIENTE — é quando/quanto a operadora paga o
    # custo. Os presets do front derivam a data da data de início da viagem.
    payment_schedule = models.JSONField('Cronograma de pagamento', default=list, blank=True)

    included_in_price = models.BooleanField('Incluir no preço de venda', default=True)
    is_active    = models.BooleanField('Ativo', default=True)
    order        = models.PositiveIntegerField('Ordem', default=0)
    notes        = models.TextField('Observações', blank=True, default='')

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return f'{self.description} ({self.get_cost_type_display()})'


class ItineraryCostPayment(models.Model):
    """Pagamento REAL de um item de custo (aba Valores › Custo real).

    Os custos declarados são cotações; aqui registra-se quanto foi de fato pago,
    por parcela: data, valor, moeda e o câmbio (para reais) daquela parcela. É
    uma camada de contas-a-pagar por cima da precificação — não altera o preço."""
    cost_item     = models.ForeignKey(ItineraryCostItem, on_delete=models.CASCADE, related_name='payments')
    # Índice da parcela do cronograma (payment_schedule) que este pagamento quita.
    # null = pagamento avulso (custo sem cronograma).
    installment_index = models.PositiveIntegerField('Parcela (índice)', null=True, blank=True)
    paid_on       = models.DateField('Data do pagamento', null=True, blank=True)
    amount        = models.DecimalField('Valor pago', max_digits=18, decimal_places=2, default=Decimal('0'))
    currency      = models.CharField('Moeda', max_length=3, blank=True, default='')   # vazio = moeda base do roteiro
    exchange_rate = models.DecimalField('Câmbio (1 moeda = X reais)', max_digits=18, decimal_places=6, default=Decimal('1'))
    # Taxa opcional sobre o pagamento (banco/IOF/etc.), na MOEDA do pagamento.
    TAX_KIND_CHOICES = [('percent', 'Percentual'), ('fixed', 'Valor fixo')]
    tax_kind      = models.CharField('Tipo da taxa', max_length=8, choices=TAX_KIND_CHOICES, default='percent')
    tax_value     = models.DecimalField('Taxa (% ou valor)', max_digits=18, decimal_places=6, default=Decimal('0'))
    note          = models.CharField('Parcela / observação', max_length=200, blank=True, default='')
    order         = models.PositiveIntegerField('Ordem', default=0)
    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)
    created_by    = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='cost_payments_created')

    class Meta:
        ordering = ['order', 'id']
        verbose_name = 'Pagamento de custo'
        verbose_name_plural = 'Pagamentos de custo'

    def __str__(self):
        return f'Pagamento {self.amount} {self.currency or "base"} (custo {self.cost_item_id})'


class ItineraryInventoryBlock(models.Model):
    """Bloqueio / disponibilidade do roteiro (aba Valores › Disponibilidade).

    Registra quantas UNIDADES (quartos, assentos ou cabines) estão bloqueadas por
    tipo de transporte e por classe. As classes vêm dos catálogos de Configurações.

    - Terrestre: `accommodations` (M2M) lista as classes de quarto do bloco. Uma
      classe só = bloco FIXO; várias = POOL compartilhado (ex.: 10 unidades que
      podem virar single OU duplo — se 1 vira single, sobram 9 pro duplo).
    - Aéreo: `airline` (companhia, opcional) + `flight_class` (classe);
      `quantity` = nº de assentos bloqueados.
    - Rodoviário: `terrestre_company` (empresa do ônibus, opcional);
      `quantity` = nº de ASSENTOS do ônibus bloqueados.
    - Navio e Trem: `ship_cabin` (cabine representante do grupo categoria+capacidade,
      ex.: 'Janela · Duplo'); `quantity` = nº de cabines. São o mesmo bloqueio com
      vocabulário diferente — o que separa é o veículo da cabine (`kind` dela).

    ATENÇÃO: 'terrestre' e 'rodoviario' são coisas diferentes. 'terrestre' é
    HOSPEDAGEM (quartos) de um roteiro rodoviário; 'rodoviario' é o ÔNIBUS
    (assentos). Só assento vira capacidade de venda — ver itineraries/capacity.py.
    """
    KIND_CHOICES = [('terrestre', 'Terrestre (quartos)'), ('rodoviario', 'Rodoviário (assentos)'),
                    ('aereo', 'Aéreo'), ('navio', 'Navio'), ('trem', 'Trem')]

    itinerary    = models.ForeignKey(Itinerary, on_delete=models.CASCADE, related_name='inventory_blocks')
    kind         = models.CharField('Tipo', max_length=10, choices=KIND_CHOICES)
    quantity     = models.PositiveIntegerField('Quantidade (unidades no bloco)', default=0)

    # Terrestre — classes de quarto permitidas (1 = fixo; várias = pool compartilhado).
    accommodations = models.ManyToManyField('config_api.ConfigAccommodation', blank=True, related_name='+')
    # Navio — grupo de cabine (categoria + capacidade), guardado pela cabine representante.
    ship_cabin   = models.ForeignKey('config_api.ConfigShipCabin', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Aéreo — companhia (opcional) + classe.
    airline      = models.ForeignKey('config_api.Airline', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    flight_class = models.ForeignKey('config_api.ConfigFlightClass', null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    # Rodoviário — MAPA de ônibus do bloqueio; `quantity` = assentos (vem do mapa).
    # A empresa continua aqui por compatibilidade com bloqueios antigos.
    bus_map      = models.ForeignKey('config_api.BusMap', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Mapa de ônibus')
    terrestre_company = models.ForeignKey('config_api.ConfigTerrestreCompany', null=True, blank=True, on_delete=models.SET_NULL, related_name='+', verbose_name='Empresa do ônibus')

    notes        = models.CharField('Observação', max_length=200, blank=True, default='')
    order        = models.PositiveIntegerField('Ordem', default=0)
    is_active    = models.BooleanField('Ativo', default=True)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['kind', 'order', 'id']

    def __str__(self):
        return f'Bloqueio {self.get_kind_display()} · {self.quantity} (roteiro {self.itinerary_id})'
