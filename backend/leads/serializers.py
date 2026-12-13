from rest_framework import serializers

from itineraries.models import Itinerary

from .models import Lead


class LeadSerializer(serializers.ModelSerializer):
    """Leitura e atendimento do lead DENTRO da intranet. Campos listados
    explicitamente (regra do projeto)."""
    responsavel_nome = serializers.SerializerMethodField()
    perfil_label = serializers.CharField(source='get_perfil_display', read_only=True)
    origem_label = serializers.CharField(source='get_origem_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = Lead
        fields = [
            'id', 'perfil', 'perfil_label', 'origem', 'origem_label',
            'nome', 'email', 'telefone', 'cidade',
            'empresa', 'documento', 'mensagem',
            'roteiro', 'roteiro_titulo', 'pagina_url',
            'status', 'status_label', 'responsavel', 'responsavel_nome', 'observacoes',
            'ip', 'user_agent',
            'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]
        # Tudo que veio do visitante é HISTÓRICO: quem atende anota em
        # `observacoes`, muda `status` e assume como `responsavel`, mas não
        # reescreve o que a pessoa digitou.
        read_only_fields = [
            'perfil', 'origem', 'nome', 'email', 'telefone', 'cidade',
            'empresa', 'documento', 'mensagem', 'roteiro', 'roteiro_titulo',
            'pagina_url', 'ip', 'user_agent',
            'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]

    def get_responsavel_nome(self, obj):
        u = obj.responsavel
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    def validate_responsavel(self, usuario):
        # Só equipe interna assume lead (ver users_api/equipe.py).
        from users_api.equipe import validar_responsavel
        return validar_responsavel(self, usuario)


class LeadPublicoSerializer(serializers.Serializer):
    """O que o SITE pode mandar. Deliberadamente NÃO é um ModelSerializer.

    Um ModelSerializer com `exclude` deixaria a porta aberta para o dia em que
    alguém acrescentar um campo ao modelo e esquecer de excluí-lo — e esta é a
    única entrada do sistema que aceita dados de quem não está logado. Aqui a
    lista é fechada por construção: o que não está escrito abaixo não entra,
    e `status`, `responsavel`, `observacoes`, `ip` e `user_agent` são
    preenchidos pelo servidor, nunca pelo navegador.
    """

    perfil = serializers.ChoiceField(choices=Lead.PERFIL_CHOICES)
    origem = serializers.ChoiceField(choices=Lead.ORIGEM_CHOICES, default='outra')

    nome = serializers.CharField(max_length=200)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True, default='')
    telefone = serializers.CharField(max_length=40, required=False, allow_blank=True, default='')
    cidade = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')

    empresa = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    documento = serializers.CharField(max_length=32, required=False, allow_blank=True, default='')
    mensagem = serializers.CharField(max_length=2000, required=False, allow_blank=True, default='')

    roteiro_id = serializers.IntegerField(required=False, allow_null=True, default=None)
    roteiro_titulo = serializers.CharField(max_length=300, required=False, allow_blank=True, default='')
    pagina_url = serializers.URLField(max_length=500, required=False, allow_blank=True, default='')

    # Armadilha: um campo que o formulário desenha escondido e que pessoa
    # nenhuma preenche. Robô de spam preenche tudo que encontra no HTML, e é
    # assim que ele se denuncia. Não substitui o throttle por IP — é a camada
    # que pega o robô que respeita o limite.
    website = serializers.CharField(required=False, allow_blank=True, default='')

    def validate_nome(self, v):
        v = (v or '').strip()
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v

    def validate(self, dados):
        # Sem e-mail E sem telefone o registro não serve para nada: ninguém
        # consegue responder. Os formulários do site pedem os dois, mas quem
        # posta direto no endpoint não passa por eles.
        if not (dados.get('email') or '').strip() and not (dados.get('telefone') or '').strip():
            raise serializers.ValidationError(
                'Informe ao menos um e-mail ou um telefone para contato.'
            )
        return dados

    def create(self, dados):
        dados.pop('website', None)          # a armadilha nunca é gravada
        roteiro_id = dados.pop('roteiro_id', None)

        # O id vem do navegador, então é palpite até prova em contrário: só
        # vira FK se existir de verdade. Não existindo, o lead entra mesmo
        # assim — `roteiro_titulo` preserva o contexto e um id errado não pode
        # custar o contato.
        roteiro = None
        if roteiro_id:
            roteiro = Itinerary.objects.filter(pk=roteiro_id, is_deleted=False).first()

        return Lead.objects.create(
            roteiro=roteiro,
            ip=self.context.get('ip'),
            user_agent=self.context.get('user_agent', ''),
            **{k: (v or '') if isinstance(v, str) else v for k, v in dados.items()},
        )
