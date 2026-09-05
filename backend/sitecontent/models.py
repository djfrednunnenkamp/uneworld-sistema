import uuid

from django.db import models

from core.storages import public_media_storage


def secure_home_image_path(instance, filename):
    """Nome de arquivo seguro (uuid) — mesmo padrão de trainings/itineraries
    (evita path traversal e colisão com o nome enviado pelo cliente)."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"sitecontent/home/{uuid.uuid4().hex}.{ext}" if ext else f"sitecontent/home/{uuid.uuid4().hex}"


class HomeContent(models.Model):
    """Textos e imagens editáveis da home (`uneworld-lp`, `/`) — singleton
    (sempre pk=1, ver `get()`). Campo em branco = o site usa o valor padrão
    hardcoded no Astro (`src/lib/home-content.ts`), então nada quebra visualmente
    até alguém preencher algo aqui.

    Publicar isto NÃO atualiza o site na hora: o `uneworld-lp` é estático e só
    lê a intranet no BUILD. Salvar aqui só grava no banco — quem faz o site
    buscar de novo e publicar é o botão "Salvar e Publicar" do painel, que
    chama `POST /api/sitecontent/publish/` (dispara o workflow do GitHub
    Actions do uneworld-lp)."""

    # ── Hero (topo) ──────────────────────────────────────────────────────
    hero_eyebrow = models.CharField('Selo (acima do título)', max_length=200, blank=True, default='')
    hero_title = models.CharField('Título principal', max_length=300, blank=True, default='')
    hero_lede = models.TextField('Texto de apoio', blank=True, default='')
    hero_cta_primary_label = models.CharField('Botão principal (texto)', max_length=60, blank=True, default='')
    hero_cta_secondary_label = models.CharField('Botão secundário (texto)', max_length=60, blank=True, default='')
    hero_meta_1 = models.CharField('Selo de destaque 1', max_length=100, blank=True, default='')
    hero_meta_2 = models.CharField('Selo de destaque 2', max_length=100, blank=True, default='')
    hero_meta_3 = models.CharField('Selo de destaque 3', max_length=100, blank=True, default='')

    # ── Destinos ─────────────────────────────────────────────────────────
    destinations_title = models.CharField('Título da seção de destinos', max_length=200, blank=True, default='')
    destinations_hero_image = models.ImageField(
        'Imagem de fundo da seção de destinos', upload_to=secure_home_image_path,
        storage=public_media_storage, null=True, blank=True,
    )

    # ── Roteiros ─────────────────────────────────────────────────────────
    roteiros_title = models.CharField('Título da seção de roteiros', max_length=200, blank=True, default='')
    roteiros_subtitle = models.CharField('Subtítulo da seção de roteiros', max_length=300, blank=True, default='')
    roteiros_cta_label = models.CharField('Botão "ver todos" (texto)', max_length=60, blank=True, default='')

    # ── Newsletter / WhatsApp ────────────────────────────────────────────
    newsletter_title = models.CharField('Título da seção de newsletter', max_length=200, blank=True, default='')
    newsletter_subtitle = models.TextField('Texto de apoio da newsletter', blank=True, default='')
    newsletter_cta_passenger_label = models.CharField('Botão "sou passageiro" (texto)', max_length=60, blank=True, default='')
    newsletter_cta_agent_label = models.CharField('Botão "sou agente" (texto)', max_length=60, blank=True, default='')

    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name = 'Conteúdo da home'
        verbose_name_plural = 'Conteúdo da home'

    def __str__(self):
        return 'Conteúdo da home'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class HomeDestinationCard(models.Model):
    """Um dos cards de destino da home (Brasil, Europa, ...). O conjunto de
    `destino_slug` é fixo — bate com os links `?destino=<slug>` já existentes
    em `/pesquisar` — por isso não há criar/excluir pelo painel, só editar
    título e imagem de cada um (semeados por `seed_home_content`)."""
    DESTINO_CHOICES = [
        ('brasil', 'Brasil'),
        ('america-central', 'Caribe e América Central'),
        ('america-do-sul', 'América do Sul'),
        ('america-do-norte', 'América do Norte'),
        ('europa', 'Europa'),
        ('asia', 'Ásia'),
        ('africa', 'África'),
        ('oriente-medio', 'Oriente Médio'),
    ]
    destino_slug = models.CharField('Destino', max_length=30, choices=DESTINO_CHOICES, unique=True)
    title = models.CharField('Título do card', max_length=100, blank=True, default='')
    image = models.ImageField(
        'Imagem do card', upload_to=secure_home_image_path,
        storage=public_media_storage, null=True, blank=True,
    )
    order = models.PositiveIntegerField('Ordem', default=0)

    class Meta:
        verbose_name = 'Card de destino (home)'
        verbose_name_plural = 'Cards de destino (home)'
        ordering = ['order']

    def __str__(self):
        return self.get_destino_slug_display()


class SiteContent(models.Model):
    """Textos do rodapé (aparece em TODA página do site) + das páginas
    Especialidades e Trabalhe Conosco — singleton (sempre pk=1, ver `get()`).
    Mesma regra da home: campo vazio usa o valor hardcoded atual no Astro, não
    quebra nada até alguém editar pelo painel.

    Não tem imagem aqui de propósito: os logos (header/footer/pagamento) já
    são geridos em Configurações → Operadora → Logos — duplicar aqui criaria
    duas fontes de verdade pra a mesma coisa."""

    # ── Rodapé ───────────────────────────────────────────────────────────
    footer_address = models.TextField('Endereço da matriz', blank=True, default='')
    footer_email = models.EmailField('E-mail de contato', blank=True, default='')
    footer_emergency_phone = models.CharField('Telefone do plantão (exibido)', max_length=40, blank=True, default='')
    footer_emergency_phone_link = models.CharField('Telefone do plantão (link tel:)', max_length=40, blank=True, default='')
    footer_emergency_schedule = models.CharField('Horário do plantão', max_length=200, blank=True, default='')
    footer_emergency_note = models.TextField('Nota do plantão (fora do horário)', blank=True, default='')
    footer_facebook_url = models.URLField('Link do Facebook', max_length=300, blank=True, default='')
    footer_instagram_url = models.URLField('Link do Instagram', max_length=300, blank=True, default='')

    # ── Especialidades ───────────────────────────────────────────────────
    especialidades_title = models.CharField('Título da página', max_length=200, blank=True, default='')
    especialidades_subtitle = models.CharField('Subtítulo da página', max_length=300, blank=True, default='')
    especialidades_cta_label = models.CharField('Botão "ver todos" (texto)', max_length=60, blank=True, default='')

    # ── Trabalhe Conosco (página + modal usam o mesmo texto) ────────────
    trabalhe_title = models.CharField('Título', max_length=200, blank=True, default='')
    trabalhe_subtitle = models.TextField('Subtítulo', blank=True, default='')

    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    class Meta:
        verbose_name = 'Conteúdo do site (rodapé e páginas)'
        verbose_name_plural = 'Conteúdo do site (rodapé e páginas)'

    def __str__(self):
        return 'Conteúdo do site'

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
