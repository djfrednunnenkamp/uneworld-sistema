from rest_framework import serializers

from .models import ContactDepartment, ContactPerson


class ContactPersonSerializer(serializers.ModelSerializer):
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = ContactPerson
        fields = [
            'id', 'department', 'name', 'role', 'email', 'phone', 'whatsapp_number',
            'photo', 'order', 'is_active',
            'created_by', 'created_by_name', 'created_at', 'updated_at',
            'is_deleted', 'deleted_at',
        ]
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']

    def get_created_by_name(self, obj):
        u = obj.created_by
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    def validate_name(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v


class ContactDepartmentSerializer(serializers.ModelSerializer):
    """Lista/edita o departamento em si. `people` vem só na LEITURA (nested,
    não-deletados) — o site (uneworld-lp) consome esse formato direto, sem
    precisar de uma segunda chamada por departamento."""
    people = serializers.SerializerMethodField()

    class Meta:
        model = ContactDepartment
        fields = ['id', 'name', 'order', 'is_active', 'people', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']
        read_only_fields = ['created_at', 'updated_at', 'is_deleted', 'deleted_at']

    def get_people(self, obj):
        qs = obj.people.filter(is_deleted=False)
        return ContactPersonSerializer(qs, many=True, context=self.context).data

    def validate_name(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v
