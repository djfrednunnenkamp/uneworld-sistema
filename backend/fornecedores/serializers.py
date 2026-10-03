from rest_framework import serializers

from .models import Fornecedor, FornecedorCartao, FornecedorContato, FornecedorConta
from .normalize import (
    only_digits, validate_cpf, validate_cnpj, normalize_status,
    normalize_category, normalize_airline_abbr, clean_text,
)


class FornecedorCartaoSerializer(serializers.ModelSerializer):
    """A foto do cartão: o endereço dela e quando entrou."""
    image = serializers.SerializerMethodField()

    class Meta:
        model  = FornecedorCartao
        fields = ['id', 'image', 'caption', 'created_at']

    def get_image(self, obj):
        try:
            return obj.image.url
        except Exception:
            return ''


# O LUGAR, EM TRÊS NÍVEIS, PRONTO PARA A TELA. Devolver só os ids obrigaria cada
# tela a baixar o catálogo inteiro para escrever "Lisboa · Portugal" — e é o
# mesmo bloco que alimenta os filtros por região.
def _lugar(obj):
    cidade, estado, pais = obj.city_ref, obj.state_ref, obj.country_ref
    continente = getattr(pais, 'continent', None)
    return {
        'city': cidade.id if cidade else None,
        'city_name': cidade.name if cidade else (obj.city or ''),
        'state': estado.id if estado else None,
        'state_name': estado.name if estado else '',
        'state_code': (estado.code or '') if estado else '',
        'country': pais.id if pais else None,
        'country_name': pais.name if pais else (obj.country or ''),
        'continent': continente.id if continente else None,
        'continent_name': continente.name if continente else '',
    }


class FornecedorContatoSerializer(serializers.ModelSerializer):
    """Uma pessoa do fornecedor. `id` entra para o salvar saber quem já existe."""
    id = serializers.IntegerField(required=False)

    class Meta:
        model  = FornecedorContato
        fields = ['id', 'name', 'role', 'email', 'phone', 'notes', 'order']


class FornecedorContaSerializer(serializers.ModelSerializer):
    """Uma conta de pagamento do fornecedor (só o fornecedor de verdade tem)."""
    id = serializers.IntegerField(required=False)

    class Meta:
        model  = FornecedorConta
        fields = ['id', 'apelido', 'currency', 'bank', 'agency', 'number', 'account_type',
                  'pix_key', 'holder', 'holder_doc', 'iban', 'swift', 'bank_address',
                  'notes', 'order']


def _sincronizar(dono, relacao, serializer, linhas):
    """As LINHAS FILHAS viajam junto com a ficha, e a lista que chega é a verdade.

    O pop-up edita contatos e contas como parte do cadastro — some uma pessoa da
    lista, acrescenta-se outra, e tudo isso é um "Salvar" só. Mandar cada linha
    numa chamada à parte faria a tela ficar meio salva quando a rede caísse no
    meio: três contatos gravados, o quarto não, e nenhum aviso que fizesse
    sentido. Aqui ou vai tudo, ou não vai nada (a view grava em transação).

    Quem tem `id` é atualizado, quem não tem nasce, e quem sumiu da lista é
    apagado — com a ORDEM vindo da posição na lista, que é como a pessoa a vê.
    """
    if linhas is None:
        return
    atuais = {o.id: o for o in getattr(dono, relacao).all()}
    vistos = set()
    for i, dados in enumerate(linhas):
        dados = dict(dados)
        dados['order'] = i
        pk = dados.pop('id', None)
        alvo = atuais.get(pk)
        if alvo:
            for campo, valor in dados.items():
                setattr(alvo, campo, valor)
            alvo.save()
            vistos.add(alvo.id)
        else:
            novo = getattr(dono, relacao).create(**dados)
            vistos.add(novo.id)
    for pk, obj in atuais.items():
        if pk not in vistos:
            obj.delete()


class FornecedorSerializer(serializers.ModelSerializer):
    """CRUD de fornecedor. Campos listados explicitamente (regra do projeto).
    CPF/CNPJ validados só quando preenchidos e guardados só com dígitos."""
    # Declarados como texto livre para as normalizações (validate_*) rodarem
    # ANTES da validação de choice/tamanho do DRF: aceitamos 'Ativo',
    # 'Cia. Aérea', CPF/CNPJ formatados etc. e normalizamos aqui.
    status       = serializers.CharField(required=False, allow_blank=True, max_length=20)
    category     = serializers.CharField(required=False, allow_blank=True, max_length=60)
    airline_abbr = serializers.CharField(required=False, allow_blank=True, max_length=10)
    cpf          = serializers.CharField(required=False, allow_blank=True, max_length=20)
    cnpj         = serializers.CharField(required=False, allow_blank=True, max_length=20)
    # Texto livre pelo mesmo motivo dos de cima: a normalização (`validate_tipo`)
    # roda ANTES da validação de escolha do DRF — um valor estranho vira
    # "fornecedor" em vez de derrubar o cadastro inteiro.
    tipo         = serializers.CharField(required=False, allow_blank=True, max_length=20)

    category_label   = serializers.ReadOnlyField()
    cpf_display      = serializers.ReadOnlyField()
    cnpj_display     = serializers.ReadOnlyField()
    document_display = serializers.ReadOnlyField()
    created_by_name  = serializers.SerializerMethodField()
    cartoes          = FornecedorCartaoSerializer(many=True, read_only=True)
    contatos         = FornecedorContatoSerializer(many=True, required=False)
    contas           = FornecedorContaSerializer(many=True, required=False)
    lugar            = serializers.SerializerMethodField()

    class Meta:
        model = Fornecedor
        fields = [
            'id', 'name', 'status', 'category', 'category_label', 'person_type', 'tipo',
            'airline_abbr', 'city', 'country', 'cpf', 'cnpj', 'cpf_display', 'cnpj_display',
            'document_display', 'company_name', 'supplier_network', 'cost_category',
            # O cartão de visita: as pessoas (várias) e por onde se fala com elas.
            'contatos', 'contas', 'website', 'met_at', 'met_on',
            # Onde fica, pelo catálogo (ids para gravar, `lugar` para mostrar).
            'city_ref', 'state_ref', 'country_ref', 'lugar', 'cartoes',
            'notes', 'created_by', 'created_by_name', 'created_at', 'updated_at',
            'is_deleted', 'deleted_at',
        ]
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']

    def get_lugar(self, obj):
        return _lugar(obj)

    def create(self, validated_data):
        contatos = validated_data.pop('contatos', None)
        contas = validated_data.pop('contas', None)
        obj = super().create(validated_data)
        _sincronizar(obj, 'contatos', FornecedorContatoSerializer, contatos)
        _sincronizar(obj, 'contas', FornecedorContaSerializer, contas)
        return obj

    def update(self, instance, validated_data):
        contatos = validated_data.pop('contatos', None)
        contas = validated_data.pop('contas', None)
        obj = super().update(instance, validated_data)
        _sincronizar(obj, 'contatos', FornecedorContatoSerializer, contatos)
        _sincronizar(obj, 'contas', FornecedorContaSerializer, contas)
        return obj

    def validate_tipo(self, v):
        """Só as duas palavras que existem; qualquer outra coisa é fornecedor —
        um valor estranho não pode fazer um cadastro sumir das duas abas."""
        v = (v or '').strip().lower()
        return v if v in dict(Fornecedor.TIPO_CHOICES) else 'fornecedor'

    def get_created_by_name(self, obj):
        u = obj.created_by
        if not u:
            return ''
        return (u.get_full_name() or u.get_username() or '').strip()

    # ── Normalizações de campo ────────────────────────────────────────────────
    def validate_name(self, v):
        v = clean_text(v)
        if not v:
            raise serializers.ValidationError('O nome é obrigatório.')
        return v

    def validate_status(self, v):
        return normalize_status(v)

    def validate_category(self, v):
        key, _matched = normalize_category(v)
        return key

    def validate_airline_abbr(self, v):
        return normalize_airline_abbr(v)

    def validate_city(self, v):
        return clean_text(v)

    def validate_country(self, v):
        return clean_text(v)

    def validate_company_name(self, v):
        return clean_text(v)

    def validate_supplier_network(self, v):
        return clean_text(v)

    def validate_cpf(self, v):
        d = only_digits(v)
        if d and not validate_cpf(d):
            raise serializers.ValidationError('CPF inválido.')
        return d

    def validate_cnpj(self, v):
        d = only_digits(v)
        if d and not validate_cnpj(d):
            raise serializers.ValidationError('CNPJ inválido.')
        return d


class FornecedorPickerSerializer(serializers.ModelSerializer):
    """O fornecedor para ESCOLHER numa lista: id, nome e identificador.

    Mesma ideia do `AgencyPickerSerializer`. Razão social, documento e a
    abreviatura da cia vêm junto porque é POR ELES que se procura tanto quanto
    pelo nome fantasia — e porque são eles que distinguem dois cadastros com
    nome parecido na hora de escolher.

    `cost_category` também entra: o pop-up de custo do roteiro puxa dela a
    categoria assim que alguém escolhe o fornecedor na busca (é o que a
    listagem já mandava). Sem ela, trocar a listagem pelo seletor faria a
    categoria parar de vir sozinha.
    """
    document_display = serializers.ReadOnlyField()

    class Meta:
        model  = Fornecedor
        # `tipo` entra porque o LEAD APARECE no seletor, marcado (Fred,
        # 02/10/2026): quem lança um custo precisa ver que aquele contato ainda
        # não é fornecedor de verdade, sem ter de abrir o cadastro.
        fields = ['id', 'name', 'company_name', 'document_display', 'airline_abbr',
                  'cost_category', 'tipo']


class FornecedorListSerializer(serializers.ModelSerializer):
    """Versão leve para a listagem (mesma ideia da AgencyListSerializer)."""
    category_label   = serializers.ReadOnlyField()
    cpf_display      = serializers.ReadOnlyField()
    cnpj_display     = serializers.ReadOnlyField()
    document_display = serializers.ReadOnlyField()
    lugar            = serializers.SerializerMethodField()
    cartoes_count    = serializers.SerializerMethodField()
    contato          = serializers.SerializerMethodField()

    def get_lugar(self, obj):
        return _lugar(obj)

    def get_contato(self, obj):
        """A PRIMEIRA pessoa, para a coluna da lista — a ordem é a de quem
        cadastrou, e a primeira é com quem se fala primeiro."""
        # `all()` e não `first()`: com o prefetch da listagem, `first()` faria
        # uma consulta por linha (ele monta outra query), e o prefetch existe
        # justamente para não fazer isso.
        c = next(iter(obj.contatos.all()), None)
        return {'name': c.name, 'role': c.role, 'email': c.email, 'phone': c.phone} if c else None

    def get_cartoes_count(self, obj):
        # Anotado no viewset (`Count`): sem isso seria uma consulta por linha.
        return getattr(obj, 'cartoes_n', None) if getattr(obj, 'cartoes_n', None) is not None else obj.cartoes.count()

    class Meta:
        model = Fornecedor
        fields = [
            'id', 'name', 'status', 'category', 'category_label', 'airline_abbr', 'tipo',
            'contato', 'website', 'met_at', 'met_on',
            'lugar', 'cartoes_count',
            'city', 'country', 'cpf', 'cnpj', 'cpf_display', 'cnpj_display',
            # `cost_category` também na LISTA: é dela que o pop-up de custo puxa a
            # categoria quando alguém escolhe o fornecedor na busca.
            'document_display', 'company_name', 'supplier_network', 'cost_category',
            'is_deleted', 'deleted_at',
        ]
