from rest_framework import serializers

from .models import HomeContent, HomeDestinationCard, SiteContent


class HomeDestinationCardSerializer(serializers.ModelSerializer):
    destino_label = serializers.CharField(source='get_destino_slug_display', read_only=True)

    class Meta:
        model = HomeDestinationCard
        fields = ['id', 'destino_slug', 'destino_label', 'title', 'image', 'order']
        read_only_fields = ['destino_slug', 'order']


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
