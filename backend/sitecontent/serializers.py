import json

from rest_framework import serializers

from .models import (
    HomeContent, HomeDestinationCard, SiteContent,
    SiteHeroPhoto, SitePartner, SitePressItem,
)


def _imagem_conferida(value, preset='photo'):
    """Passa a imagem pelo pipeline central (`core.images` via
    `validate_document_file`): valida o CONTEÚDO real, corta metadados (EXIF e
    GPS) e devolve a versão re-encodada em WebP.

    Sem isto, o campo aceitava qualquer arquivo com qualquer tamanho e o
    guardava no storage PÚBLICO — um `.html` ali é uma página executável servida
    pelo nosso domínio, e uma foto de celular entrega a casa de quem a tirou."""
    if not value:
        return value
    from django.core.exceptions import ValidationError as DjangoValidationError
    from passengers.validators import validate_document_file
    try:
        return validate_document_file(value, allow_images=True, preset=preset)
    except DjangoValidationError as e:
        raise serializers.ValidationError(e.messages)


class HomeDestinationCardSerializer(serializers.ModelSerializer):
    destino_label = serializers.CharField(source='get_destino_slug_display', read_only=True)

    class Meta:
        model = HomeDestinationCard
        fields = ['id', 'destino_slug', 'destino_label', 'title', 'image', 'order']
        read_only_fields = ['destino_slug', 'order']

    def validate_image(self, value):
        return _imagem_conferida(value)


class HomeContentSerializer(serializers.ModelSerializer):
    destination_cards = HomeDestinationCardSerializer(many=True, read_only=True, source='_ordered_cards')

    class Meta:
        model = HomeContent
        fields = [
            'hero_eyebrow', 'hero_title', 'hero_lede',
            'hero_cta_primary_label', 'hero_cta_secondary_label',
            'hero_meta_1', 'hero_meta_2', 'hero_meta_3',
            'destinations_title', 'destinations_hero_image',
            'roteiros_title', 'roteiros_subtitle', 'roteiros_cta_label',
            'newsletter_title', 'newsletter_subtitle',
            'newsletter_cta_passenger_label', 'newsletter_cta_agent_label',
            'updated_at', 'destination_cards',
        ]
        read_only_fields = ['updated_at']

    # `destination_cards` lê de `obj._ordered_cards` — um atributo comum
    # (não uma relação real), montado pela view (`views.py`) antes de
    # serializar, pra evitar uma query própria de dentro do serializer.


class SiteContentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteContent
        fields = [
            'footer_address', 'footer_email',
            'footer_emergency_phone', 'footer_emergency_phone_link',
            'footer_emergency_schedule', 'footer_emergency_note',
            'footer_facebook_url', 'footer_instagram_url',
            'especialidades_title', 'especialidades_subtitle', 'especialidades_cta_label',
            'trabalhe_title', 'trabalhe_subtitle',
            'updated_at',
        ]
        read_only_fields = ['updated_at']


# ── Listas do site: parceiros, na mídia e fotos de capa ─────────────────────
#
# Os três serializers são usados SEM `request` no contexto, como os de cima: a
# URL da imagem sai como o storage a entrega — absoluta no S3 (produção),
# `/media/...` em desenvolvimento. O site sabe tratar o caminho relativo.

class _Interruptor(serializers.BooleanField):
    """Booleano que, AUSENTE do formulário, fica ausente.

    Em multipart o DRF lê campo booleano que não veio como `False` (é assim que
    um checkbox desmarcado chega num form HTML). Aqui as criações com imagem
    sobem em multipart, e o item nasceria desligado do site sem ninguém ter
    pedido — o padrão do contrato é nascer ATIVO (o default do model)."""
    default_empty_html = serializers.empty


class _ItemDeListaSerializer(serializers.ModelSerializer):
    is_active = _Interruptor(required=False)


class _ComLogoSerializer(_ItemDeListaSerializer):
    logo_url = serializers.CharField(read_only=True)

    def validate_logo(self, value):
        # Preset de logo (1600px). O pipeline mantém o canal alfa — PNG com
        # fundo transparente sai WebP com fundo transparente, e não preto.
        return _imagem_conferida(value, preset='logo')


class SitePartnerSerializer(_ComLogoSerializer):
    class Meta:
        model = SitePartner
        fields = ['id', 'name', 'link', 'logo', 'logo_external_url', 'logo_url', 'order', 'is_active']


class SitePressItemSerializer(_ComLogoSerializer):
    class Meta:
        model = SitePressItem
        fields = ['id', 'outlet', 'title', 'link', 'logo', 'logo_external_url', 'logo_url', 'order', 'is_active']


class _PaginasField(serializers.ListField):
    """Lista de páginas em que a foto de capa aparece.

    A foto sobe em multipart, e multipart não tem lista: o front manda a chave
    repetida (`pages=home&pages=contato`) ou um JSON num campo só
    (`pages=["home"]`). O segundo é o único jeito de mandar a lista VAZIA —
    que aqui quer dizer "todas as páginas". Em JSON chega a lista de verdade."""
    child = serializers.ChoiceField(choices=SiteHeroPhoto.PAGE_CHOICES)

    def to_internal_value(self, data):
        if isinstance(data, (list, tuple)) and len(data) == 1 and isinstance(data[0], str):
            unico = data[0].strip()
            if unico == '':
                data = []
            elif unico.startswith('['):
                data = unico
        if isinstance(data, str):
            try:
                data = json.loads(data) if data.strip() else []
            except ValueError:
                raise serializers.ValidationError('Lista de páginas inválida.')
        # Sem repetição e na ordem em que as páginas existem no site.
        escolhidas = set(super().to_internal_value(data))
        return [slug for slug, _ in SiteHeroPhoto.PAGE_CHOICES if slug in escolhidas]


class SiteHeroPhotoSerializer(_ItemDeListaSerializer):
    image_url = serializers.SerializerMethodField()
    pages = _PaginasField(required=False)

    class Meta:
        model = SiteHeroPhoto
        fields = ['id', 'title', 'image', 'image_url', 'focus_x', 'focus_y', 'pages', 'order', 'is_active']

    def get_image_url(self, obj):
        try:
            return obj.image.url if obj.image else ''
        except ValueError:
            return ''

    def validate_image(self, value):
        # Preset 'photo' (lado maior até 4000px): a foto de capa é panorâmica e
        # ocupa a largura inteira da tela — não pode encolher como um logo.
        return _imagem_conferida(value)
