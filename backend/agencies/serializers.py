import re

from rest_framework import serializers
from .models import Agency


class AgencySerializer(serializers.ModelSerializer):
    logo_url = serializers.SerializerMethodField()
    logo_original_url = serializers.SerializerMethodField()
    display_name = serializers.ReadOnlyField()
    # Só informa SE o token está configurado — o segredo nunca volta pro front (nem
    # pra operadora). O token é gravado só pelo endpoint autentique-config (agência).
    has_autentique_token = serializers.SerializerMethodField()
    promoter_name = serializers.SerializerMethodField()

    def get_has_autentique_token(self, obj):
        return bool((obj.autentique_token or '').strip())

    def get_promoter_name(self, obj):
        u = obj.promoter
        if not u:
            return None
        return f'{u.first_name} {u.last_name}'.strip() or u.username

    class Meta:
        model  = Agency
        # Lista explícita (A-13) — sem '__all__'. Campos de auditoria/soft-delete
        # são só-leitura (o backend os gerencia); os demais são editáveis pela tela.
        fields = [
            'id', 'agency_type', 'person_type', 'status', 'cnpj', 'cpf', 'display_name',
            'company_name', 'name', 'last_name', 'state_registration',
            'municipal_registration', 'responsible', 'phone', 'mobile', 'email',
            'website', 'commission_rate', 'cep', 'street', 'number', 'complement',
            'neighborhood', 'city', 'state', 'country', 'receives_mail',
            'pix_key_type', 'pix_key', 'use_agency_pix', 'pix_keys', 'bank_accounts',
            'auto_sign_allowed', 'auto_sign', 'autentique_email', 'has_autentique_token',
            'promoter', 'promoter_name',
            'notes', 'logo_url',
            'logo_original_url', 'logo_crop',
            'created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at',
        ]
        # auto_sign/e-mail/token são geridos SÓ pelo endpoint autentique-config (admin
        # da agência) — read-only aqui pra a operadora não os alterar pelo form normal.
        # Só auto_sign_allowed (permissão) é editável pela operadora (agencies_edit).
        read_only_fields = ['created_by', 'created_at', 'updated_at', 'is_deleted', 'deleted_at', 'logo_crop',
                            'auto_sign', 'autentique_email']
        # QUEM CONFERE O DOCUMENTO É O `_cobrar_documento_unico`, e não o
        # validador automático. Com as `UniqueConstraint` no model (migração
        # 0026), o DRF pendura um `UniqueValidator` em cada campo — e ele
        # procura em TODO mundo, IGNORANDO a condição do índice. Três estragos
        # de uma vez: recusava o rascunho (que a condição deixa de fora), e
        # com isso a ficha que se salva sozinha enquanto se digita parava de
        # salvar; recusava também contra agência da LIXEIRA, dizendo só "já
        # existe" onde o certo é "reative"; e, por ser erro de campo, a recusa
        # saía SEM o bloco `duplicado`, então a tela não tinha como oferecer
        # juntar. A lista vazia tira só ele; tamanho máximo e caracteres
        # proibidos continuam, que o próprio `CharField` acrescenta. (A mesma
        # pedra do `PassengerSerializer`.)
        extra_kwargs = {'cnpj': {'validators': []}, 'cpf': {'validators': []}}

    # ── Dados bancários ──────────────────────────────────────────────────────
    # Banco, tipo de conta e moeda vêm das Configurações (Bancos, Tipos de conta
    # bancária, Moedas) e são guardados pelo NOME/CÓDIGO — a conta continua
    # dizendo o que era mesmo que alguém renomeie o item da lista depois.
    PIX_TIPOS = {'cpf', 'cnpj', 'email', 'telefone', 'aleatorio'}
    LIMITE_DE_ITENS = 20

    @staticmethod
    def _uma_preferida(itens):
        """A ESTRELINHA é de um só: vale a primeira marcada. Lista sem nenhuma
        marcada tem a primeira como preferida — é ela que o contrato usa."""
        marcada = next((i for i, x in enumerate(itens) if x.get('preferred')), 0 if itens else None)
        for i, x in enumerate(itens):
            x['preferred'] = i == marcada
        return itens

    def validate_pix_keys(self, valor):
        """Só as chaves preenchidas, sem repetir, com o tipo que o sistema conhece."""
        if not isinstance(valor, list):
            raise serializers.ValidationError('Envie uma lista de chaves PIX.')
        saida, vistas = [], set()
        for item in valor:
            if not isinstance(item, dict):
                continue
            chave = str(item.get('key') or '').strip()[:200]
            tipo = str(item.get('key_type') or '').strip()
            if not chave:
                continue
            if tipo and tipo not in self.PIX_TIPOS:
                raise serializers.ValidationError(f'Tipo de chave PIX desconhecido: {tipo}.')
            if (tipo, chave.lower()) in vistas:
                continue
            vistas.add((tipo, chave.lower()))
            saida.append({'key_type': tipo, 'key': chave, 'preferred': bool(item.get('preferred'))})
        if len(saida) > self.LIMITE_DE_ITENS:
            raise serializers.ValidationError(f'No máximo {self.LIMITE_DE_ITENS} chaves PIX.')
        return self._uma_preferida(saida)

    def validate_bank_accounts(self, valor):
        """Conta sem banco, agência nem número é linha em branco: sai."""
        if not isinstance(valor, list):
            raise serializers.ValidationError('Envie uma lista de contas bancárias.')
        limites = {'bank': 150, 'account_type': 80, 'branch': 20, 'account': 30}
        saida = []
        for item in valor:
            if not isinstance(item, dict):
                continue
            conta = {k: str(item.get(k) or '').strip()[:n] for k, n in limites.items()}
            conta['currency'] = str(item.get('currency') or '').strip().upper()[:3]
            if not any(conta[k] for k in ('bank', 'branch', 'account')):
                continue
            saida.append({**{k: conta[k] for k in ('bank', 'account_type', 'currency', 'branch', 'account')},
                          'preferred': bool(item.get('preferred'))})
        if len(saida) > self.LIMITE_DE_ITENS:
            raise serializers.ValidationError(f'No máximo {self.LIMITE_DE_ITENS} contas bancárias.')
        return self._uma_preferida(saida)

    def validate(self, attrs):
        """A chave PREFERIDA (a da estrelinha) é espelhada em `pix_key_type`/
        `pix_key` — é o que o contrato e as importações leem. E quem ainda manda
        só o par antigo (a importação de CSV) troca a preferida."""
        attrs = super().validate(attrs)
        if 'pix_keys' in attrs:
            preferida = next((k for k in attrs['pix_keys'] if k.get('preferred')), {})
            attrs['pix_key_type'] = preferida.get('key_type', '')
            attrs['pix_key'] = preferida.get('key', '')
        elif 'pix_key' in attrs:
            chave = (attrs.get('pix_key') or '').strip()
            tipo = attrs.get('pix_key_type', self.instance.pix_key_type if self.instance else '')
            outras = [dict(k, preferred=False) for k in ((self.instance.pix_keys or []) if self.instance else [])
                      if not k.get('preferred') and k.get('key') != chave]
            nova = [{'key_type': tipo or '', 'key': chave, 'preferred': True}] if chave else []
            attrs['pix_keys'] = self._uma_preferida(nova + outras)
        self._cobrar_documento_unico(attrs)
        return attrs

    def _cobrar_documento_unico(self, attrs):
        """UM CNPJ (OU CPF), UMA AGÊNCIA — inclusive contra quem está na lixeira.

        ESTA PORTA NÃO EXISTIA (Fred, 03/10/2026). O `check-cnpj` do pop-up
        "Nova agência" conferia o documento na ENTRADA, e só ali: ele não vê o
        rascunho de outra pessoa (rascunho é privado de quem o começou) e nem
        é consultado de novo na hora de salvar. Resultado: duas pessoas
        cadastrando a mesma agência ao mesmo tempo terminavam as duas, e o
        sistema ficava com DOIS cadastros do mesmo CNPJ — cada um com o seu
        pedaço dos dados, e `ensure_agency_admin_user` provisionando um admin
        para o cadastro repetido. O passageiro já era barrado aqui; a agência
        passava reto.

        O documento é procurado nas DUAS colunas (`cnpj` e `cpf`): a agência
        pode ser pessoa física, e `Agency.save()` muda o número de coluna ao
        trocar o tipo de pessoa. Procurar só na coluna do tipo atual deixaria
        passar justamente a ficha que trocou de tipo.

        Rascunho fica de fora, como no passageiro: é cadastro pela metade e
        não reserva documento nenhum. Quem salva primeiro fica com a ficha.
        """
        from django.db.models import Q
        from core.documento_unico import grafias_do_documento, recusar_duplicado
        from users_api.permissions import agency_scope_ids

        pedido = self.context.get('request')
        tipo = attrs.get('person_type', getattr(self.instance, 'person_type', 'juridica'))
        campo = 'cpf' if tipo == 'fisica' else 'cnpj'
        # PATCH que não fala do documento cai no que já está gravado — e ele
        # importa, porque finalizar um rascunho é só mandar `status`.
        valor = ((attrs[campo] if campo in attrs else getattr(self.instance, campo, '')) or '').strip()
        if not re.sub(r'\D', '', valor):
            return
        status = attrs.get('status', getattr(self.instance, 'status', None))
        if status == 'rascunho':
            return
        # O RASCUNHO QUE ESTÁ VIRANDO FICHA É COBRADO COMO SE FOSSE NOVO: é
        # nesta virada que ele entra no espaço do documento único (o mesmo
        # raciocínio de `passengers/serializers.py::_cobrar_cpf_unico`).
        virando_ficha = (self.instance is not None
                         and self.instance.status == 'rascunho' and status != 'rascunho')
        if not virando_ficha and self.instance is not None and (getattr(self.instance, campo) or '') == valor:
            return
        formas = grafias_do_documento(valor)
        qs = (Agency.objects.filter(Q(cnpj__in=formas) | Q(cpf__in=formas))
              .exclude(status='rascunho'))
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        # A ficha VIVA é sempre a resposta certa quando ela existe; a da
        # lixeira só entra quando não há nenhuma viva.
        outra = qs.filter(is_deleted=False).first() or qs.first()
        if outra is None:
            return
        rotulo = 'CPF' if campo == 'cpf' else 'CNPJ'
        nome = outra.company_name or outra.name or f'Agência #{outra.pk}'
        if outra.is_deleted:
            recusar_duplicado(
                campo,
                f'Este {rotulo} é de uma agência EXCLUÍDA ({nome}). Reative o cadastro '
                f'dela em vez de criar outro — o mesmo {rotulo} não pode ter dois cadastros.',
                outra, nome, pode_juntar=False, request=pedido)
        escopo = agency_scope_ids(getattr(pedido, 'user', None))
        visivel = escopo is None or outra.pk in escopo
        recusar_duplicado(
            campo, f'Este {rotulo} já está cadastrado em outra agência ({nome}).',
            outra, nome, pode_juntar=visivel, request=pedido)

    def to_internal_value(self, data):
        # O site pode ser informado só com o domínio (ex.: "exemplo.com.br").
        # O URLField exige esquema, então prefixamos https:// quando faltar,
        # evitando o falso "URL inválida" para quem não digita http/https.
        site = data.get('website') if hasattr(data, 'get') else None
        if isinstance(site, str):
            s = site.strip()
            if s and '://' not in s:
                data = data.copy()
                data['website'] = 'https://' + s
        return super().to_internal_value(data)

    def get_logo_url(self, obj):
        if not obj.logo:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.logo.url) if request else obj.logo.url

    def get_logo_original_url(self, obj):
        if not obj.logo_original:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.logo_original.url) if request else obj.logo_original.url


class AgencyPickerSerializer(serializers.ModelSerializer):
    """A agência para ESCOLHER numa lista: id, nome e logo, nada mais.

    O seletor precisa da lista inteira para encontrar qualquer agência (com duas
    mil cadastradas, carregar uma fatia é responder "nenhum resultado" para o
    nome certo). Mandar as dezoito colunas da listagem só para desenhar um nome
    são 900 kB por abertura de pop-up — daqui saem uns 100.
    """
    display_name = serializers.ReadOnlyField()
    logo_url     = serializers.SerializerMethodField()

    class Meta:
        model  = Agency
        # Razão social e CNPJ vêm junto porque é POR ELES que se procura tanto
        # quanto pelo nome fantasia: "Milena" é a razão social de quem se chama
        # "MILVIAGENS", e ninguém decora qual dos dois está no cadastro.
        fields = ['id', 'name', 'company_name', 'cnpj', 'cpf', 'email', 'display_name', 'logo_url']

    def get_logo_url(self, obj):
        if not obj.logo:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.logo.url) if request else obj.logo.url


class AgencyListSerializer(serializers.ModelSerializer):
    logo_url = serializers.SerializerMethodField()
    # Nome de exibição pronto (nunca vazio) — usado em pickers/listas.
    display_name = serializers.ReadOnlyField()
    promoter_name = serializers.SerializerMethodField()
    promoter_avatar = serializers.SerializerMethodField()

    class Meta:
        model  = Agency
        # `responsible`, `state`, `website` e `agency_type` não têm coluna na tela:
        # vão junto porque a BUSCA da listagem procura por eles (Fred,
        # 30/09/2026 — "qualquer dado ali deles, que seja um dado mais
        # individual"). O responsável é justamente o dado individual dentro de um
        # cadastro de empresa: é o nome da pessoa com quem se fala.
        fields = ['id', 'name', 'last_name', 'company_name', 'display_name', 'email', 'cnpj', 'cpf', 'person_type',
                  'agency_type', 'phone', 'mobile', 'responsible', 'website',
                  'city', 'state', 'status', 'commission_rate', 'logo_url',
                  'promoter', 'promoter_name', 'promoter_avatar', 'is_deleted', 'deleted_at']

    def get_logo_url(self, obj):
        if not obj.logo:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(obj.logo.url) if request else obj.logo.url

    def get_promoter_name(self, obj):
        u = obj.promoter
        if not u:
            return None
        return f'{u.first_name} {u.last_name}'.strip() or u.username

    def get_promoter_avatar(self, obj):
        # Foto de perfil do promotor (UserPermissions.avatar) — o front carrega pela
        # função central de mídia (media.js). None quando não há foto.
        u = obj.promoter
        perms = getattr(u, 'permissions', None) if u else None
        if not perms or not perms.avatar:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(perms.avatar.url) if request else perms.avatar.url
