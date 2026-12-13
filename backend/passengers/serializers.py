import re

from django.db.models import Q
from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator
from agencies.models import Agency
from config_api.models import ConfigSpecialNeed, ConfigAllergy
from users_api.permissions import has_any_perm
from .models import Passenger, PassengerDocument, DocumentRequest, DocumentInProgress
from .validators import validate_document_file


# Campos sensíveis (documentos, contato, endereço, data de nascimento) — só
# aparecem para usuários com a permissão `passengers_view_full`.
SENSITIVE_FIELDS = {
    'cpf', 'rg', 'rg_issue_date', 'rg_issuer',
    'passport', 'passport_country', 'passport_issue', 'passport_expiry',
    'passport2', 'passport2_country',
    'rne', 'rne_expiry', 'rne_issue',
    'birth_date', 'birth_place',
    'email', 'email_emergency1', 'email_emergency2',
    'phone1', 'phone2', 'mobile',
    'cep', 'street', 'number', 'complement', 'neighborhood',
}


class SensitiveFieldsMixin:
    """Remove SENSITIVE_FIELDS da representação para quem não tem passengers_view_full."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not has_any_perm(user, 'passengers_view_full'):
            for field in SENSITIVE_FIELDS:
                data.pop(field, None)
        return data


def _recorte_do_pedido(valor):
    """O retângulo como ele chega — dicionário (JSON) ou texto (multipart).

    O envio do documento é `multipart` porque leva o arquivo, e ali TODO campo é
    string: o `{"x":0,...}` chegava como texto e `normalizar` devolvia "sem
    recorte" em silêncio — o corte feito ao anexar simplesmente sumia.
    """
    if isinstance(valor, str):
        import json
        try:
            return json.loads(valor or '{}')
        except ValueError:
            return {}
    return valor


def juntar_faces(frente, verso, guardar_divisao=None):
    """Empilha as duas faces num arquivo só (ver core.images).

    Só vale para IMAGEM: um PDF já pode trazer as duas páginas, e recortar
    página de PDF para colar numa imagem seria trocar um documento legível por
    um retrato dele. Nesse caso o verso é ignorado — e a tela nem o oferece.
    """
    from django.core.files.uploadedfile import InMemoryUploadedFile
    from core.images import juntar_frente_e_verso, CONTENT_TYPE
    import io
    frente.seek(0)
    if frente.read(4) == b'%PDF':
        frente.seek(0)
        return frente
    frente.seek(0)
    dados, divisao = juntar_frente_e_verso(frente, verso, com_divisao=True)
    if guardar_divisao is not None:
        guardar_divisao(divisao)
    buf = io.BytesIO(dados)
    nome = 'documento-frente-e-verso.webp'
    juntado = InMemoryUploadedFile(buf, 'file', nome, CONTENT_TYPE, len(dados), None)
    # Este arquivo JÁ é a saída do pipeline de imagem (decodificado das duas
    # faces, normalizado, sem EXIF/GPS/ICC, em WebP). A marca evita que
    # `validate_document_file` o decodifique e re-encode de novo — trabalho
    # idêntico, segundos de CPU, e uma geração a mais de perda.
    juntado.ja_passou_pelo_pipeline = True
    return juntado


def nome_do_documento(doc, rotulo_do_tipo_do_doc):
    """Como o documento se chama na tela. Regra única — a lista de documentos do
    passageiro e a listagem geral mostram o MESMO nome."""
    if doc.label:
        return doc.label
    # Carteira profissional: mostra "OAB — Nº 12345" em vez do tipo genérico
    if doc.doc_type == 'prof_card' and doc.doc_number:
        return f"{doc.doc_number} — {doc.issued_by}" if doc.issued_by else doc.doc_number
    if doc.issued_by:
        return f"{rotulo_do_tipo_do_doc} — {doc.issued_by}"
    return rotulo_do_tipo_do_doc


class PassengerListSerializer(SensitiveFieldsMixin, serializers.ModelSerializer):
    agency_names    = serializers.SerializerMethodField()
    # Os IDs, além dos nomes: o seletor da reserva compara com a agência da
    # reserva para pôr os dela primeiro e etiquetar quem é de outra — por nome
    # não dá, porque `agency_names` formata (pessoa física vira "Nome Sobrenome")
    # e o seletor de agências formata de outro jeito. Sai do mesmo prefetch.
    agency_ids      = serializers.PrimaryKeyRelatedField(source='agencies', many=True, read_only=True)
    docs_a_conferir = serializers.SerializerMethodField()

    class Meta:
        model  = Passenger
        # `rg` e `passport` não têm coluna na tela: vão junto porque a BUSCA da
        # listagem procura por eles (Fred, 30/09/2026 — "o CPF dos passageiros,
        # data de nascimento, tudo isso"). São dois campos curtos, e os dois já
        # estão em SENSITIVE_FIELDS: quem não tem `passengers_view_full` não os
        # recebe e, portanto, também não acha por eles.
        fields = ['id', 'first_name', 'last_name', 'full_name', 'email',
                  'mobile', 'phone1', 'cpf', 'rg', 'passport', 'birth_date', 'diet_type',
                  'is_foreign', 'nationality', 'gender', 'is_verified',
                  'city', 'state', 'status', 'agency_names', 'agency_ids', 'docs_a_conferir',
                  'is_deleted', 'deleted_at']

    def get_docs_a_conferir(self, obj):
        """O que o CLIENTE mandou e ninguém conferiu ainda.

        Vai na listagem — e não só na ficha — porque conferir é trabalho de
        rotina: quem abre Passageiros de manhã precisa ver de onde partir sem
        entrar em cadastro por cadastro. Só id, nome e tipo: o suficiente para a
        coluna, a lista ao passar o mouse e abrir a conferência dali mesmo.

        Para quem não tem nada pendente (a maioria), sai uma lista vazia — o
        peso na resposta é praticamente zero. O `to_attr` do viewset evita uma
        consulta por passageiro; sem ele (uso avulso do serializer), cai no
        filtro direto."""
        docs = getattr(obj, 'docs_pendentes', None)
        if docs is None:
            docs = obj.documents.filter(review_status='pending')
        rotulos = self.context.setdefault('_rotulos_de_tipo', {})
        saida = []
        for d in docs:
            if d.doc_type not in rotulos:
                rotulos[d.doc_type] = rotulo_do_tipo(d.doc_type)
            saida.append({
                'id': d.id,
                'doc_type_label': rotulos[d.doc_type],
                'display_name': nome_do_documento(d, rotulos[d.doc_type]),
            })
        return saida

    def get_agency_names(self, obj):
        names = []
        for a in obj.agencies.all():
            if a.person_type == 'fisica':
                names.append(a.company_name or f'{a.name} {a.last_name}'.strip() or str(a))
            else:
                names.append(a.name or a.company_name or str(a))
        return ', '.join(filter(None, names))


class PassengerPickerSerializer(serializers.ModelSerializer):
    """O passageiro para ESCOLHER numa lista: id, nome e o documento, nada mais.

    O seletor precisa da lista inteira para achar qualquer pessoa (com dez mil
    cadastradas, carregar uma fatia é responder "nenhum resultado" para o nome
    certo). Mandar as vinte colunas da listagem — mais os nomes das agências de
    cada um — só para desenhar um nome custa megabytes por abertura de pop-up.

    Sem `SensitiveFieldsMixin`: aqui não sai nada além do que a linha mostra.

    O `gender` entra porque o contrato o usa para PALPITAR a acomodação (casal ×
    twin) assim que duas pessoas são escolhidas. Sem ele, quem monta um contrato
    novo escolhendo gente na busca recebia sempre "Duplo Twin" e corrigia na mão
    — o palpite só acertava ao REABRIR o contrato, onde o gênero vem no
    `passenger_data`. É uma letra por linha, não muda o peso da resposta.
    """
    class Meta:
        model  = Passenger
        fields = ['id', 'full_name', 'cpf', 'email', 'gender']


class PassengerSerializer(SensitiveFieldsMixin, serializers.ModelSerializer):
    agencies = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Agency.objects.all(), required=False
    )
    agency_names = serializers.SerializerMethodField()
    special_needs = serializers.PrimaryKeyRelatedField(
        many=True, queryset=ConfigSpecialNeed.objects.all(), required=False
    )
    special_needs_data = serializers.SerializerMethodField()
    allergies = serializers.PrimaryKeyRelatedField(
        many=True, queryset=ConfigAllergy.objects.all(), required=False
    )
    allergies_data = serializers.SerializerMethodField()
    # E-mail opcional (rascunho pode não ter). Guardamos '' como None para não
    # colidir no unique (vários NULL são permitidos; vários '' não seriam).
    email = serializers.EmailField(required=False, allow_blank=True, allow_null=True)

    class Meta:
        model  = Passenger
        # Lista explícita (A-13) — sem '__all__'. Auditoria/soft-delete só-leitura.
        fields = [
            'id', 'first_name', 'last_name', 'full_name', 'email',
            'email_emergency1', 'email_emergency2', 'native_language',
            'other_languages', 'birth_date', 'birth_place', 'nationality',
            'other_nationalities', 'gender', 'profession', 'is_foreign',
            'is_verified', 'is_guide', 'cpf', 'rg', 'rg_issue_date', 'rg_issuer',
            'passport', 'passport_country', 'passport_issue', 'passport_expiry',
            'passport2', 'passport2_country', 'rne', 'rne_expiry', 'rne_issue',
            'phone1', 'phone2', 'mobile', 'flight_class', 'seat_preference',
            'seat_position', 'diet_type', 'diet_notes', 'receives_mail', 'cep',
            'street', 'number', 'complement', 'neighborhood', 'city', 'state',
            'country', 'status', 'notes', 'photo', 'agencies', 'agency_names',
            'special_needs', 'special_needs_data',
            'allergies', 'allergies_data',
            'created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at']
        # QUEM CONFERE O CPF É O `validate_cpf`, e não o validador automático.
        # Com a `UniqueConstraint` no model, o DRF pendura um `UniqueValidator`
        # no campo — e ele procura em TODO mundo, ignorando a condição do
        # índice: recusava o rascunho (que a condição deixa de fora) e a ficha
        # que se salva sozinha enquanto se digita parava de salvar. A lista
        # vazia tira só ele; tamanho máximo e caracteres proibidos continuam,
        # que o próprio `CharField` acrescenta.
        extra_kwargs = {'cpf': {'validators': []}}

    # Identidade que "não muda": uma vez o cadastro VERIFICADO (pela equipe
    # interna), a agência não pode mais alterar estes campos.
    IDENTITY_LOCK_FIELDS = ('first_name', 'last_name', 'full_name', 'cpf', 'birth_date', 'gender')

    def validate(self, attrs):
        from users_api.permissions import agency_scope_ids
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        # Usuário de agência (não é equipe interna/superusuário).
        if agency_scope_ids(user) is not None:
            # O selo "verificado" é exclusivo da equipe interna — a agência nunca
            # o define nem o remove (ignora o que vier no payload).
            attrs.pop('is_verified', None)
            # Cadastro já verificado → identidade travada para a agência.
            if self.instance is not None and self.instance.is_verified:
                blocked = {
                    f: 'Cadastro verificado: a agência não pode alterar este dado.'
                    for f in self.IDENTITY_LOCK_FIELDS
                    if f in attrs and attrs[f] != getattr(self.instance, f)
                }
                if blocked:
                    raise serializers.ValidationError(blocked)
        # UM CPF (E UM E-MAIL), UM CADASTRO. Daqui, e não de um
        # `validate_<campo>`: as duas conferências precisam do `status` para
        # saber se este cadastro está VIRANDO ficha — e um validador de campo
        # só enxerga o próprio valor. A recusa leva junto o bloco `duplicado`
        # (de quem é a ficha, dá para juntar). Ver `core/documento_unico.py`.
        self._cobrar_cpf_unico(attrs)
        self._cobrar_email_unico(attrs)
        return attrs

    def _cobrar_cpf_unico(self, attrs):
        """UM CPF, UM CADASTRO — inclusive contra quem está na lixeira.

        O banco tem a trava de verdade (o índice condicional
        `uniq_cpf_de_passageiro_ativo`, migração 0038); esta porta é a que
        EXPLICA — ela diz de quem é a ficha e, quando dá, oferece juntar, em
        vez de deixar o `IntegrityError` virar um 500 sem recado. E ela olha
        TAMBÉM os excluídos (que o índice deixa de fora), porque a
        exclusão aqui é reversível — criar a segunda ficha com o CPF de alguém
        que está na lixeira é criar um cadastro que já existe, só que escondido
        (relato do Fred, 24/09/2026). O caminho certo, que a tela oferece, é
        REATIVAR o que está lá.

        Rascunho fica de fora: ele é um cadastro pela metade, privado de quem o
        começou, e costuma ser a própria pessoa tentando de novo.
        """
        from core.documento_unico import grafias_do_documento, recusar_duplicado
        from users_api.permissions import agency_scope_ids

        pedido = self.context.get('request')

        # PATCH que nem fala em CPF cai no CPF que já está gravado — e ele
        # importa, porque finalizar um rascunho é só mandar `status`.
        value = (attrs['cpf'] if 'cpf' in attrs else getattr(self.instance, 'cpf', '')) or ''
        digits = re.sub(r'\D', '', value)
        if not digits:
            return
        # O RASCUNHO NÃO É COBRADO. A ficha se salva sozinha enquanto se digita
        # (autosave como rascunho): cobrar aqui encheria a tela de erro no meio
        # da digitação, por um cadastro que ainda não existe. A porta é o
        # salvamento de verdade — e é ela que recusa.
        status = attrs.get('status', getattr(self.instance, 'status', None))
        if status == 'rascunho':
            return
        # O RASCUNHO QUE ESTÁ VIRANDO FICHA É COBRADO COMO SE FOSSE NOVO.
        #
        # Era por aqui que a corrida acabava em erro 500 (Fred, 03/10/2026): o
        # rascunho JÁ tinha o CPF guardado desde o salvamento automático, então
        # "o CPF não mudou" o dispensava da conferência — e a trava do banco,
        # que ignora rascunho mas não ignora ficha viva, estourava sozinha na
        # hora de finalizar. É exatamente nesta virada que o cadastro ENTRA no
        # espaço do documento único; antes dela ele não estava lá.
        virando_ficha = (self.instance is not None
                         and self.instance.status == 'rascunho' and status != 'rascunho')
        # CPF QUE NÃO MUDOU NÃO É COBRADO. O banco já tem repetições vindas de
        # antes desta regra (e das importações de planilha, que entram por
        # fora): cobrar na edição travaria justamente as fichas que alguém
        # abriu para ARRUMAR. O que a regra impede é criar mais uma.
        if not virando_ficha and self.instance is not None and (self.instance.cpf or '') == value:
            return
        qs = (Passenger.objects.filter(cpf__in=grafias_do_documento(value))
              .exclude(cpf='').exclude(status='rascunho'))
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        outro = qs.first()
        if outro is None:
            return
        if outro.is_deleted:
            recusar_duplicado(
                'cpf',
                'Este CPF é de um passageiro EXCLUÍDO. Reative o cadastro dele '
                'em vez de criar outro — o mesmo CPF não pode ter dois cadastros.',
                outro, outro.full_name or f'Passageiro #{outro.pk}',
                pode_juntar=False, request=pedido)
        # JUNTAR é escrever na ficha que venceu. Usuário de agência só escreve
        # (e só enxerga) nas fichas das agências dele: para ele, a ficha de
        # fora continua sendo só um "já existe". O caminho dele é o
        # `claim-cpf`, que ADICIONA a pessoa à agência sem abrir o cadastro.
        escopo = agency_scope_ids(getattr(pedido, 'user', None))
        visivel = escopo is None or outro.agencies.filter(id__in=escopo).exists()
        recusar_duplicado(
            'cpf', 'Este CPF já está cadastrado em outro passageiro.',
            outro, outro.full_name or f'Passageiro #{outro.pk}',
            pode_juntar=visivel, request=pedido)

    def validate_email(self, value):
        # Vazio vira NULL: vários NULL não colidem no unique, e é assim que o
        # rascunho (e o estrangeiro sem e-mail) cabe na coluna.
        return value or None

    def _cobrar_email_unico(self, attrs):
        """E-MAIL É ÚNICO POR PASSAGEIRO — com a mesma saída do CPF.

        Mensagem clara em vez de deixar estourar no banco (que viraria erro
        genérico), e, quando a ficha do outro é visível, o bloco `duplicado`
        para a tela oferecer JUNTAR em vez de parar.

        UMA DIFERENÇA, E ELA NÃO É ESCOLHA NOSSA: ao contrário do CPF, aqui o
        rascunho RESERVA o e-mail. O `unique` desta coluna é do campo, sem
        condição nenhuma (o do CPF é um índice condicional que deixa rascunho
        de fora), então ignorar rascunho aqui só trocaria um 400 explicado por
        um 500 do banco. Por isso o choque com um cadastro inacabado ganha
        texto próprio: quem o lê precisa entender por que não enxerga a ficha
        que está no caminho — ela é privada de quem a começou.
        """
        from core.documento_unico import marcar_duplicado
        from users_api.permissions import agency_scope_ids

        if 'email' not in attrs and self.instance is not None:
            return
        value = attrs.get('email') or ''
        if not value:
            return
        if self.instance is not None and (self.instance.email or '') == value:
            return
        qs = Passenger.objects.filter(email__iexact=value, is_deleted=False)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        outro = qs.first()
        if outro is None:
            return
        pedido = self.context.get('request')
        if outro.status == 'rascunho':
            meu = outro.created_by_id == getattr(getattr(pedido, 'user', None), 'id', None)
            raise serializers.ValidationError({'email': [
                'Você já usou este e-mail num cadastro que ficou pela metade — '
                'termine aquele (aba Rascunhos) em vez de começar outro.' if meu else
                'Este e-mail está num cadastro que outra pessoa ainda não terminou. '
                'Use outro e-mail ou peça a ela para finalizar.']})
        escopo = agency_scope_ids(getattr(pedido, 'user', None))
        visivel = escopo is None or outro.agencies.filter(id__in=escopo).exists()
        marcar_duplicado(pedido, 'email', outro,
                         outro.full_name or f'Passageiro #{outro.pk}', visivel)
        raise serializers.ValidationError(
            {'email': ['Este e-mail já está cadastrado em outro passageiro.']})

    def validate_photo(self, value):
        # Foto é PII: passa pelo pipeline central (core.images), que valida o
        # conteúdo real, remove EXIF/GPS e converte para WebP.
        if value:
            return validate_document_file(value, allow_images=True, preset='avatar')
        return value

    def get_agency_names(self, obj):
        def _name(a):
            if a.person_type == 'fisica':
                return a.company_name or f'{a.name} {a.last_name}'.strip() or str(a)
            return a.name or a.company_name or str(a)
        return [{'id': a.id, 'name': _name(a)} for a in obj.agencies.all()]

    def get_special_needs_data(self, obj):
        return [{'id': n.id, 'name': n.name} for n in obj.special_needs.all()]

    def get_allergies_data(self, obj):
        return [{'id': a.id, 'name': a.name} for a in obj.allergies.all()]

    def create(self, validated_data):
        agencies = validated_data.pop('agencies', [])
        special_needs = validated_data.pop('special_needs', [])
        allergies = validated_data.pop('allergies', [])
        passenger = super().create(validated_data)
        passenger.agencies.set(agencies)
        passenger.special_needs.set(special_needs)
        passenger.allergies.set(allergies)
        # Usuário de agência: garante que o passageiro criado fique ligado à(s)
        # agência(s) dele — senão ele não conseguiria nem ver o que acabou de criar.
        from users_api.permissions import agency_scope_ids
        req = self.context.get('request')
        scope = agency_scope_ids(getattr(req, 'user', None) if req else None)
        if scope:
            from agencies.models import Agency
            passenger.agencies.add(*Agency.objects.filter(id__in=scope))
        return passenger

    def update(self, instance, validated_data):
        agencies = validated_data.pop('agencies', None)
        special_needs = validated_data.pop('special_needs', None)
        allergies = validated_data.pop('allergies', None)
        passenger = super().update(instance, validated_data)
        if agencies is not None:
            passenger.agencies.set(agencies)
        if special_needs is not None:
            passenger.special_needs.set(special_needs)
        # `None` = o PATCH nem falou de alergia; lista vazia = apagou todas.
        if allergies is not None:
            passenger.allergies.set(allergies)
        return passenger


class RecorteField(serializers.Field):
    """O retângulo do recorte — que NUNCA recusa o que chega.

    Duas razões para não ser o `JSONField` de fábrica:

    · ELE CHEGA DE DUAS FORMAS. A edição manda `application/json` (vem um
      dicionário); o ENVIO é `multipart`, porque leva o arquivo junto, e ali
      todo campo é string.

    · UM RETÂNGULO ESTRAGADO NÃO PODE IMPEDIR O ENVIO. O `JSONField` recusava o
      pedido inteiro com 400 — e a pessoa ficava sem conseguir anexar o
      passaporte por causa do enquadramento. O documento é o que importa: o que
      não faz sentido vira "sem recorte" (`normalizar`), que é a foto inteira.
    """

    def to_representation(self, value):
        return value or {}

    def to_internal_value(self, data):
        from core.recorte import normalizar
        return normalizar(_recorte_do_pedido(data))


class PassengerDocumentSerializer(serializers.ModelSerializer):
    reviewed_by_name = serializers.SerializerMethodField()
    recorte       = RecorteField(required=False)
    download_url  = serializers.SerializerMethodField()
    preview_url   = serializers.SerializerMethodField()
    doc_type_label = serializers.SerializerMethodField()
    display_name   = serializers.SerializerMethodField()
    # Como o arquivo se CHAMA quando desce para a pasta de Downloads. Vem do
    # servidor (regra única em `core/nomesDeDownload.py`) porque o nome tem de
    # ser o mesmo no botão da tela, no ZIP da lista e no histórico — e porque o
    # nome que o cliente deu ao arquivo não é mais guardado em lugar nenhum.
    download_name  = serializers.SerializerMethodField()
    # A tela precisa saber se dá para endireitar UM LADO só: o documento tem a
    # marca da emenda (guardado com as duas faces) ou é de um tipo que tem verso.
    dois_lados     = serializers.SerializerMethodField()

    class Meta:
        model  = PassengerDocument
        fields = [
            'id', 'doc_type', 'doc_type_label', 'label', 'display_name',
            'doc_number', 'doc_model', 'doc_category',
            'issued_date', 'expiry_date', 'issued_by', 'extra_fields',
            'file',
            'download_name', 'file_size', 'mime_type', 'notes',
            'uploaded_at', 'download_url', 'preview_url', 'divisao_y', 'dois_lados', 'recorte',
            # De onde veio e em que pé está a conferência (o que o cliente manda
            # entra como 'pending' e não vale até alguém olhar).
            'origin', 'review_status', 'review_note', 'reviewed_at', 'reviewed_by_name',
        ]
        read_only_fields = ['file_size', 'mime_type', 'uploaded_at', 'divisao_y',
                            'origin', 'review_status', 'reviewed_at', 'reviewed_by_name']
        extra_kwargs = {'file': {'write_only': True}}  # não expõe o caminho do arquivo na API

    def get_dois_lados(self, obj):
        if obj.divisao_y:
            return True
        # Documento guardado antes da marca: vale o tipo (RG e CNH têm verso; o
        # servidor procura a emenda na imagem na hora de girar).
        return bool((obj.mime_type or '').startswith('image/')) and tem_verso(obj.doc_type)

    def get_reviewed_by_name(self, obj):
        u = obj.reviewed_by
        return (u.get_full_name() or u.username) if u else ''

    # Mapa de fallback para tipos hardcoded (caso CustomDocType ainda não esteja populado)
    _LABEL_FALLBACK = {
        'passport':   'Passaporte',
        'rg':         'Carteira de Identidade (RG)',
        'cnh':        'Carteira de Motorista (CNH)',
        'visa':       'Visto',
        'birth_cert': 'Certidão de Nascimento',
        'residence':  'Comprovante de Residência',
        'vaccine':    'Vacina',
        'other':      'Outro documento',
    }

    def get_doc_type_label(self, obj):
        from config_api.models import CustomDocType
        try:
            return CustomDocType.objects.get(key=obj.doc_type).label
        except Exception:
            return self._LABEL_FALLBACK.get(obj.doc_type, obj.doc_type)

    def get_download_url(self, obj):
        return f"/api/passengers/documents/{obj.id}/download/"

    # O que a view `preview` sabe servir inline com segurança (ela confere os
    # BYTES do arquivo, não este campo — aqui é só quem vale a pena tentar).
    _PREVIA_SERVIVEL = ('image/', 'application/pdf')

    def get_preview_url(self, obj):
        """O endereço da prévia — de foto E de PDF.

        Só imagem tinha prévia, e PDF é metade dos documentos que chegam
        (escâner de cartório, CNH digital, comprovante do banco). Sem esta URL
        o front não tinha o que mostrar: a lista exibia um emoji, o pop-up de
        conferência dizia "sem prévia — baixe o arquivo", e quem enviou não via
        o que enviou. A view já serve PDF inline (`%PDF` está na allowlist de
        assinatura), então faltava só deixar de esconder o endereço.

        Quem consome decide COMO desenhar pelo `mime_type`, que vai no mesmo
        JSON: foto é `<img>`, PDF é a primeira página desenhada pelo pdf.js.
        """
        return obj.preview_url

    def get_display_name(self, obj):
        return nome_do_documento(obj, self.get_doc_type_label(obj))

    def get_download_name(self, obj):
        from core.nomesDeDownload import nome_de_documento_de_passageiro
        return nome_de_documento_de_passageiro(obj, rotulo=self.get_doc_type_label(obj))

    def validate(self, attrs):
        from core.recorte import normalizar

        request = self.context.get('request')
        if request and request.FILES.get('file'):
            f = request.FILES['file']
            verso = request.FILES.get('file_back')
            recorte = normalizar(_recorte_do_pedido(request.data.get('recorte')))
            if verso is not None:
                # FRENTE E VERSO viram um arquivo só, aqui — antes de tudo o
                # mais. Assim o resto do sistema (validação, conferência,
                # download, PDF) continua lidando com UM documento, que é o que
                # um RG sempre foi.
                #
                # ╔══════════════════════════════════════════════════════════╗
                # ║  E O ENQUADRAMENTO DELAS TAMBÉM É METADADO.              ║
                # ╚══════════════════════════════════════════════════════════╝
                #
                # Até 25/09/2026 este era o único lugar do sistema em que o
                # corte entrava nos PIXELS, e a razão estava escrita aqui: um
                # retângulo guardado aponta para UMA imagem, e estas são duas
                # que viram uma. Era verdade — e deixou de ser no dia em que o
                # recorte passou a ter um valor POR LADO (`core/recorte.py`):
                # a frente e o verso viram faixas da imagem empilhada, e cada
                # faixa tem o enquadramento dela.
                #
                # Com isso cai a última exceção: TUDO o que se enquadra neste
                # sistema é reversível, aqui como na edição. O que a pessoa
                # cortou fora no envio continua no disco, e "voltar à foto
                # inteira" volta mesmo — que é o que o Fred pediu ("como poder
                # reverter tudo no padrão do sistema").
                #
                # A CONTA É DIRETA: o retângulo vem em frações da FACE, e a
                # face vira uma faixa por escala uniforme — as frações
                # continuam valendo. A emenda branca de 6 px entra na faixa da
                # frente (3 px de um lado, 3 do outro), o que desloca o corte
                # em menos de meio por cento; corrigir isso custaria carregar
                # a altura de cada face até aqui, para ganhar três pixels.
                recorte_verso = normalizar(_recorte_do_pedido(request.data.get('recorte_verso')))
                marca = {}
                f = juntar_faces(f, verso, guardar_divisao=lambda y: marca.update(y=y))
                # A linha onde a frente termina viaja junto: é ela que permite
                # endireitar um lado só depois, sem quebrar o outro — e é ela
                # que diz onde cada faixa começa, na hora de servir.
                attrs['divisao_y'] = marca.get('y')
                recorte = normalizar({'frente': recorte, 'verso': recorte_verso})
            # Imagem volta convertida em WebP; PDF volta como veio. O arquivo
            # gravado é o processado — nunca os bytes originais do cliente.
            f = validate_document_file(f)
            attrs['file']          = f
            attrs['file_size']     = f.size
            attrs['mime_type']     = f.content_type or ''
            # O CORTE DO ENVIO É METADADO, como o da edição: o arquivo sobe
            # inteiro e o retângulo fica ao lado dele. Foi a queixa do Fred
            # (24/09/2026) — ele cortava ao anexar e, ao reabrir o corte, não
            # conseguia "aumentar de volta o espaço que tinha comido", porque
            # os pixels já tinham ido embora no envio.
            attrs['recorte'] = recorte
        # OS CAMPOS PERSONALIZADOS chegam SOLTOS, um por chave
        # (`nome_do_passageiro=MARIA`), tanto da tela da agência quanto do link
        # do cliente — é assim que os campos de coluna já chegavam, e uma
        # segunda forma de mandar a mesma coisa é uma segunda chance de errar.
        # Quem separa o que é coluna do que é personalizado é o TIPO.
        bruto = getattr(self, 'initial_data', None)
        tipo = attrs.get('doc_type') or getattr(self.instance, 'doc_type', '')
        if bruto is not None and 'extra_fields' not in attrs:
            extras = extras_do_tipo(tipo, bruto)
            if extras or self.instance is None:
                # Editando, só mexe no que veio: o que não foi mandado continua
                # guardado (a tela de edição pode não mostrar todos os campos).
                atual = dict(getattr(self.instance, 'extra_fields', None) or {})
                atual.update(extras)
                attrs['extra_fields'] = atual
        return _com_o_formato_do_tipo(attrs, self.instance)


# ── O FORMATO DE CADA CAMPO DE TEXTO, APLICADO AO GRAVAR ───────────────────
# O tipo de documento diz como cada campo de texto se comporta: que caracteres
# aceita, se aceita espaço e em que caixa grava (`core/formatoDoCampo.py`). A
# tela já aplica enquanto a pessoa digita — mas a página do LINK está fora do
# sistema, e regra que só existe na tela não é regra. Aqui é onde ela vale para
# as duas portas, porque as duas passam por este serializer.
_CAMPOS_DE_TEXTO = ('doc_number', 'doc_category', 'issued_by', 'doc_model', 'label')


def _com_o_formato_do_tipo(attrs, instance=None):
    tipo = attrs.get('doc_type') or getattr(instance, 'doc_type', '')
    if not tipo:
        return attrs
    from config_api.models import CustomDocField
    from core.formatoDoCampo import aplicar_formato, formato_do_campo, serve_no_padrao, tamanho_do_padrao
    campos = {f.key: f for f in CustomDocField.objects.filter(doc_type__key=tipo, field_type='text')}
    erros = {}
    for k in _CAMPOS_DE_TEXTO:
        if k not in attrs or not isinstance(attrs[k], str) or k not in campos:
            continue
        campo = campos[k]
        valor = aplicar_formato(attrs[k], **formato_do_campo(campo))
        # O TETO corta; o DESENHO recusa. São coisas diferentes: passar do
        # tamanho é excesso (dá para aparar sem inventar), mas não caber na
        # forma significa que o dado é outro — cortar ali seria gravar um
        # documento errado calado.
        teto = campo.max_length or tamanho_do_padrao(campo.pattern)
        if teto and len(valor) > teto:
            valor = valor[:teto]
        if not serve_no_padrao(valor, campo.pattern):
            erros[k] = [f'"{campo.label}" não está no formato esperado.']
        attrs[k] = valor
    if erros:
        raise serializers.ValidationError(erros)
    return attrs


class DocumentRequestSerializer(serializers.ModelSerializer):
    """O pedido como a AGÊNCIA o vê. O token vai junto — é ele que vira o
    endereço e o QR na tela de quem pediu."""
    doc_labels      = serializers.SerializerMethodField()
    faltando        = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    situacao        = serializers.CharField(read_only=True)

    class Meta:
        model  = DocumentRequest
        fields = ['id', 'passenger', 'doc_types', 'doc_labels', 'faltando', 'token',
                  'requires_birth_date', 'created_by_name', 'created_at', 'expires_at',
                  'opens', 'used_at', 'revoked_at', 'situacao']
        read_only_fields = ['token', 'created_by_name', 'created_at', 'expires_at',
                            'opens', 'used_at', 'revoked_at', 'situacao', 'doc_labels', 'faltando']

    def get_doc_labels(self, obj):
        return [rotulo_do_tipo(t) for t in (obj.doc_types or [])]

    def get_faltando(self, obj):
        return obj.faltando()

    def get_created_by_name(self, obj):
        u = obj.created_by
        return (u.get_full_name() or u.username) if u else ''


def rotulo_do_tipo(doc_type):
    """O nome do tipo de documento como a pessoa o conhece.

    A lista viva é `CustomDocType` (Configurações); os pares antigos do model
    são a rede de segurança para quem ainda não semeou o cadastro."""
    from config_api.models import CustomDocType
    t = CustomDocType.objects.filter(key=doc_type).first()
    if t:
        return t.label
    return dict(PassengerDocument.DOC_TYPE_CHOICES).get(doc_type, doc_type or 'Documento')


def tem_verso(doc_type):
    """O tipo é de frente E VERSO? (Configurações › Tipos de documento.)"""
    from config_api.models import CustomDocType
    return bool(CustomDocType.objects.filter(key=doc_type, two_sided=True).exists())


def campos_obrigatorios_do_tipo(doc_type):
    """Os campos que o tipo exige — a MESMA regra que a tela da agência aplica
    (CustomDocField.required), agora também no servidor.

    Ela vivia só no front, e isso bastava enquanto quem preenchia era a equipe.
    Com a porta aberta ao cliente, o formulário que chega é o que ele quiser
    mandar: sem esta lista, um passaporte entraria sem número e sem validade —
    e ninguém descobre isso até o dia do embarque.

    Vale para TODOS os campos do tipo, inclusive os que a casa criou: eles são
    guardados em `PassengerDocument.extra_fields`, então marcar "obrigatório"
    num campo personalizado significa o que está escrito na tela."""
    from config_api.models import CustomDocField
    return [f.key for f in CustomDocField.objects.filter(doc_type__key=doc_type, required=True)
                                                 .order_by('order', 'id')]


# ── OS CAMPOS QUE A CASA CRIOU ─────────────────────────────────────────────
# O tipo de documento é configurável, e o que se acrescenta ali ("Nome do
# passageiro", "Nome da mãe") não tem coluna no banco — nem poderia ter, porque
# nasce depois dele. Vai para `extra_fields`, por chave.
#
# Esta função é a ÚNICA porta: as duas maneiras de um documento entrar (a
# agência anexando e o cliente pelo link) passam por aqui, senão uma delas
# guardaria e a outra não — que é exatamente como o defeito começou.
COLUNAS_DO_DOCUMENTO = {
    'doc_number', 'doc_model', 'doc_category', 'issued_date', 'expiry_date',
    'issued_by', 'label', 'notes', 'doc_type', 'file', 'file_back',
}


def extras_do_tipo(doc_type, dados):
    """O que veio para os campos personalizados daquele tipo, já formatado.

    Só entra o que o TIPO declara: chave que ninguém cadastrou não vira dado
    guardado — o formulário que chega pelo link é o que o cliente quiser mandar.
    """
    if not doc_type:
        return {}
    from config_api.models import CustomDocField
    from core.formatoDoCampo import aplicar_formato, formato_do_campo, serve_no_padrao, tamanho_do_padrao
    saida, erros = {}, {}
    for f in CustomDocField.objects.filter(doc_type__key=doc_type).order_by('order', 'id'):
        if f.key in COLUNAS_DO_DOCUMENTO:
            continue
        v = dados.get(f.key)
        if v in (None, ''):
            continue
        v = str(v)
        if f.field_type == 'text':
            # A mesma regra de formato das colunas (core/formatoDoCampo.py): o
            # teto corta, o desenho recusa.
            v = aplicar_formato(v, **formato_do_campo(f))
            teto = f.max_length or tamanho_do_padrao(f.pattern)
            if teto and len(v) > teto:
                v = v[:teto]
            if not serve_no_padrao(v, f.pattern):
                erros[f.key] = [f'"{f.label}" não está no formato esperado.']
        saida[f.key] = v
    if erros:
        raise serializers.ValidationError(erros)
    return saida


class DocumentInProgressSerializer(serializers.ModelSerializer):
    """A marca de "este documento está sendo feito", como a tela a lê.

    `atrasado` e `dias_de_atraso` vêm CALCULADOS do servidor, e não da data
    solta: a conta depende de que dia é hoje, e o navegador de quem olha a lista
    pode estar com o relógio em qualquer fuso (ou errado). O e-mail de atraso e
    a cor da coluna precisam concordar.
    """
    # SEM PAÍS é o caso normal (só o visto costuma precisar de um), mas o DRF o
    # tornava OBRIGATÓRIO: ele entra na trava de "uma marca aberta por
    # documento", e campo de trava sem valor-padrão vira campo exigido. O
    # `default=''` devolve o campo ao que ele é — opcional — sem abrir mão da
    # trava.
    country            = serializers.CharField(required=False, allow_blank=True,
                                               default='', max_length=120)
    doc_type_display   = serializers.SerializerMethodField()
    created_by_name    = serializers.SerializerMethodField()
    resolved_by_name   = serializers.SerializerMethodField()
    atrasado           = serializers.SerializerMethodField()
    dias_de_atraso     = serializers.SerializerMethodField()

    class Meta:
        # A TRAVA ESCRITA EM GENTE. O DRF monta sozinho a validação da trava do
        # banco ("uma marca aberta por documento"), e a frase dele é
        # "os campos passenger, doc_type, country devem criar um set único" —
        # quem lê isso na tela não descobre que a pessoa JÁ ESTÁ marcada, nem
        # que a marca pode estar em outra lista. A regra é a mesma; só o texto
        # muda.
        validators = [
            # O recorte é a FILA do queryset, e não `condition=`: a condição do
            # DRF exige que o campo dela venha no corpo do pedido, e
            # `resolved_at` não vem (é só de leitura) — o que fazia toda criação
            # morrer com "resolved_at é obrigatório". Filtrar o queryset dá a
            # mesma regra: a trava só olha as marcas ABERTAS.
            UniqueTogetherValidator(
                queryset=DocumentInProgress.objects.filter(resolved_at__isnull=True),
                fields=('passenger', 'doc_type', 'country'),
                message='Esta pessoa já está marcada como providenciando este documento — '
                        'pode ter sido marcada por outra lista. Abra a marca para mudar o prazo.',
            ),
        ]
        model  = DocumentInProgress
        fields = ['id', 'passenger', 'doc_type', 'doc_type_display', 'country', 'deadline',
                  'notes', 'created_by', 'created_by_name', 'created_at',
                  'resolved_at', 'resolved_by', 'resolved_by_name', 'resolved_document',
                  'atrasado', 'dias_de_atraso']
        read_only_fields = ['created_by', 'created_at', 'resolved_at', 'resolved_by',
                            'resolved_document']

    def _hoje(self):
        from django.utils import timezone
        return timezone.localdate()

    def get_atrasado(self, obj):        return obj.atrasado(self._hoje())
    def get_dias_de_atraso(self, obj):  return obj.dias_de_atraso(self._hoje())

    def get_doc_type_display(self, obj):
        return dict(PassengerDocument.DOC_TYPE_CHOICES).get(obj.doc_type, obj.doc_type)

    def _nome(self, user):
        return (user.get_full_name() or user.username) if user else ''

    def get_created_by_name(self, obj):   return self._nome(obj.created_by)
    def get_resolved_by_name(self, obj):  return self._nome(obj.resolved_by)

    def validate_deadline(self, value):
        """Prazo no passado não é prazo — é um atraso cadastrado já vencido.

        Recusamos só na CRIAÇÃO: uma marca antiga continua válida depois que o
        prazo passa (é justamente o estado que ela existe para mostrar), e
        editar a observação dela não pode exigir remarcar a data.
        """
        from django.utils import timezone
        if self.instance is None and value and value < timezone.localdate():
            raise serializers.ValidationError('O prazo já passou. Combine uma data de hoje em diante.')
        return value
