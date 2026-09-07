from rest_framework import serializers

from .models import ContactDepartment, ContactPerson


class ContactPersonSerializer(serializers.ModelSerializer):
    """A pessoa como o site precisa dela.

    Três campos deixam de ser digitados aqui e passam a vir do usuário
    vinculado: a FOTO, o CARGO e o "aparece no site". O que estava gravado na
    pessoa continua valendo como reserva — quem não tem usuário (o Artur
    Fernando é o caso hoje) não desaparece da página por isso.

    `photo_url`/`role_effective` existem como campos SEPARADOS de `photo`/`role`
    para a tela de edição da intranet continuar mostrando (e salvando) o que
    está gravado na pessoa, sem confundir com o que veio do usuário."""
    created_by_name = serializers.SerializerMethodField()
    photo_url       = serializers.SerializerMethodField()
    role_effective  = serializers.SerializerMethodField()
    show_on_site    = serializers.SerializerMethodField()
    user_name       = serializers.SerializerMethodField()

    class Meta:
        model = ContactPerson
        fields = [
            'id', 'department', 'user', 'user_name', 'name', 'role', 'role_effective',
            'region', 'email', 'phone', 'whatsapp_number',
            'photo', 'photo_url', 'show_on_site', 'order', 'is_active',
            'created_by', 'created_by_name', 'created_at', 'updated_at',
            'is_deleted', 'deleted_at',
        ]
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']

    def get_created_by_name(self, obj):
        u = obj.created_by
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    @staticmethod
    def _perms(obj):
        """A linha de permissões do usuário vinculado, ou None.

        `permissions` é OneToOne e pode não existir (ela nasce na primeira
        leitura do usuário), então o RelatedObjectDoesNotExist é caso normal,
        não erro."""
        if not obj.user_id:
            return None
        return getattr(obj.user, 'permissions', None)

    def get_photo_url(self, obj):
        """A foto que o site mostra: a da pessoa, se alguém subiu uma aqui;
        senão a do usuário. Hoje `photo` está vazia nas 20 pessoas e o avatar
        existe em 18 delas — na prática, quem responde é o usuário."""
        if obj.photo:
            return obj.photo.url
        perms = self._perms(obj)
        if perms and perms.avatar:
            return perms.avatar.url
        return ''

    def get_role_effective(self, obj):
        """O cargo: o do cadastro de Usuários manda. Sem usuário (ou sem cargo
        escolhido nele), cai no texto gravado na pessoa — é o que preserva as
        entradas de GESTORES, que hoje trazem cargo escrito à mão."""
        perms = self._perms(obj)
        if perms and perms.job_role_id:
            return perms.job_role.name
        return obj.role or ''

    def get_show_on_site(self, obj):
        """Respeita o togglezinho do usuário.

        Sem usuário vinculado devolve True: a pessoa foi cadastrada NESTA tela
        justamente para aparecer na página, e não existe toggle em lugar nenhum
        para ela. Fazer o contrário sumiria com quem ninguém pediu para sumir."""
        perms = self._perms(obj)
        if perms is None:
            return True
        return bool(perms.show_on_site)

    def get_user_name(self, obj):
        u = obj.user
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
        qs = (obj.people.filter(is_deleted=False)
              .select_related('user', 'user__permissions', 'user__permissions__job_role'))
        dados = ContactPersonSerializer(qs, many=True, context=self.context).data
        # `?para=site`: quem esconde alguém é o togglezinho do usuário, e ele só
        # vale para a PÁGINA. A tela de edição da intranet (sem o parâmetro)
        # continua listando todo mundo — senão desligar o toggle de uma pessoa
        # a faria desaparecer também de onde se administra a lista, e ninguém
        # conseguiria ligar de volta. Mesma convenção do `?para=seletor` em
        # users_api.
        if self._para_o_site():
            dados = [p for p in dados if p.get('show_on_site')]
        return dados

    def _para_o_site(self):
        req = self.context.get('request')
        return bool(req and req.query_params.get('para') == 'site')

    def validate_name(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v
