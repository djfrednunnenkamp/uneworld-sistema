from rest_framework import serializers

from .models import Training


def _imagem_conferida(value):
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
        return validate_document_file(value, allow_images=True)
    except DjangoValidationError as e:
        raise serializers.ValidationError(e.messages)


class TrainingSerializer(serializers.ModelSerializer):
    """CRUD de treinamento. Campos listados explicitamente (regra do projeto)."""
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Training
        fields = [
            'id', 'title', 'category', 'speaker', 'date',
            'cover_image', 'video_file', 'video_url',
            'is_published', 'order',
            'created_by', 'created_by_name', 'created_at', 'updated_at',
            'is_deleted', 'deleted_at',
        ]
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']

    def get_created_by_name(self, obj):
        u = obj.created_by
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    def validate_cover_image(self, value):
        return _imagem_conferida(value)

    def validate_video_file(self, value):
        """O vídeo do treinamento passa pela mesma barreira dos outros vídeos do
        sistema: extensão, tamanho (200 MB) e magic do contêiner. Era um
        `FileField` sem validação nenhuma, gravando no storage PÚBLICO — o que
        aceitava qualquer arquivo, de qualquer tamanho, servido pelo nosso
        domínio."""
        if not value:
            return value
        from django.core.exceptions import ValidationError as DjangoValidationError
        from passengers.validators import validate_video_file
        try:
            return validate_video_file(value)
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages)

    def validate_title(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O título é obrigatório.')
        return v
