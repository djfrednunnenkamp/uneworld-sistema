from rest_framework import serializers

from .models import Training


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

    def validate_title(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O título é obrigatório.')
        return v
