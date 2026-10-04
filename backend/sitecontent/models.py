import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from core.storages import public_media_storage


def secure_home_image_path(instance, filename):
    """Nome de arquivo seguro (uuid) — mesmo padrão de trainings/itineraries
    (evita path traversal e colisão com o nome enviado pelo cliente)."""
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"sitecontent/home/{uuid.uuid4().hex}.{ext}" if ext else f"sitecontent/home/{uuid.uuid4().hex}"


def _caminho_seguro(pasta, filename):
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    return f"sitecontent/{pasta}/{uuid.uuid4().hex}.{ext}" if ext else f"sitecontent/{pasta}/{uuid.uuid4().hex}"


def secure_partner_logo_path(instance, filename):
    return _caminho_seguro('partners', filename)


def secure_press_logo_path(instance, filename):
    return _caminho_seguro('press', filename)


def secure_hero_photo_path(instance, filename):
    return _caminho_seguro('hero', filename)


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


class ItemDeListaDoSite(models.Model):
    """O que as listas editáveis do site têm em comum (parceiros, na mídia, fotos
    de capa): posição, ligado/desligado, quem criou e a lixeira.

    `is_active` é o interruptor do SITE — a lista da intranet mostra ativos e
    inativos, e é o `uneworld-lp` que filtra no build. `is_deleted` é a lixeira
    do sistema (ver core/soft_delete.py): excluir não remove a linha.

    Como o resto do app, salvar aqui NÃO dispara build: o site só muda quando
    alguém clica em "Publicar site" (`POST /api/sitecontent/publish/`)."""
    order = models.PositiveIntegerField('Ordem', default=0)
    is_active = models.BooleanField('Visível no site', default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='%(class)s_created',
        verbose_name='Criado por',
    )
    created_at = models.DateTimeField('Criado em', auto_now_add=True)
    updated_at = models.DateTimeField('Atualizado em', auto_now=True)

    is_deleted = models.BooleanField('Excluído', default=False, db_index=True)
    deleted_at = models.DateTimeField('Excluído em', null=True, blank=True)

    class Meta:
        abstract = True
        ordering = ['order', 'id']


class ComLogo(models.Model):
    """Logo com duas origens: o arquivo enviado pela intranet (`logo`) ou um
    endereço de fora (`logo_external_url`). O segundo existe por causa da carga
    inicial — os logos que o site já mostrava moram no WordPress antigo, e
    semear a lista não podia depender de baixar arquivo no deploy. O arquivo
    enviado vence; ver `logo_url`."""
    logo_external_url = models.URLField('Logo (link externo)', max_length=500, blank=True, default='')

    class Meta:
        abstract = True

    @property
    def logo_url(self):
        """O logo que o site deve usar: o arquivo enviado, senão o link externo,
        senão vazio."""
        if self.logo:
            try:
                return self.logo.url
            except ValueError:
                pass
        return self.logo_external_url or ''


class SitePartner(ComLogo, ItemDeListaDoSite):
    """Parceiro ou certificação do carrossel de logos da página Sobre Nós."""
    name = models.CharField('Nome', max_length=150)
    link = models.URLField('Link', max_length=500, blank=True, default='')
    logo = models.ImageField(
        'Logo', upload_to=secure_partner_logo_path,
        storage=public_media_storage, null=True, blank=True,
    )

    class Meta(ItemDeListaDoSite.Meta):
        verbose_name = 'Parceiro (site)'
        verbose_name_plural = 'Parceiros e certificações (site)'

    def __str__(self):
        return self.name


class SitePressItem(ComLogo, ItemDeListaDoSite):
    """Matéria da imprensa — um card de "Na mídia" da página Sobre Nós."""
    outlet = models.CharField('Veículo', max_length=150)
    title = models.CharField('Título da matéria', max_length=300)
    link = models.URLField('Link da matéria', max_length=500)
    logo = models.ImageField(
        'Logo do veículo', upload_to=secure_press_logo_path,
        storage=public_media_storage, null=True, blank=True,
    )

    class Meta(ItemDeListaDoSite.Meta):
        verbose_name = 'Matéria na mídia (site)'
        verbose_name_plural = 'Na mídia (site)'

    def __str__(self):
        return f'{self.outlet} — {self.title}'


class SiteHeroPhoto(ItemDeListaDoSite):
    """Foto do catálogo que se reveza nos banners do site (home, sobre-nós,
    treinamentos e contato). Enquanto a lista estiver vazia, o site usa o
    catálogo embutido nele.

    A lista nasce com as 13 fotos desse catálogo: quem as põe é o comando
    `semear_fotos_de_capa`, chamado pelo `entrypoint.sh` a cada subida (e que só
    age se a lista nunca teve foto)."""
    PAGE_CHOICES = [
        ('home', 'Home'),
        ('sobre-nos', 'Sobre nós'),
        ('treinamentos', 'Treinamentos'),
        ('contato', 'Contato'),
    ]
    title = models.CharField('Descrição interna', max_length=150, blank=True, default='')
    image = models.ImageField('Foto', upload_to=secure_hero_photo_path, storage=public_media_storage)
    # Ponto focal em % — vira o `object-position` do banner, que corta a foto
    # de jeitos diferentes em cada largura de tela.
    focus_x = models.PositiveSmallIntegerField(
        'Ponto focal horizontal (%)', default=50,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    focus_y = models.PositiveSmallIntegerField(
        'Ponto focal vertical (%)', default=45,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    # Lista de slugs de `PAGE_CHOICES`. Vazia = a foto vale para TODAS as páginas.
    pages = models.JSONField('Páginas', default=list, blank=True)

    class Meta(ItemDeListaDoSite.Meta):
        verbose_name = 'Foto de capa (site)'
        verbose_name_plural = 'Fotos de capa (site)'

    def __str__(self):
        return self.title or f'Foto de capa #{self.pk}'
