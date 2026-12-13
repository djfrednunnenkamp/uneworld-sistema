from rest_framework import serializers

from .models import CalendarPreference, EmailLog, CalendarEvent
from .preferencias_de_email import aplicar_mapa, para_o_front


class CalendarPreferenceSerializer(serializers.ModelSerializer):
    # ── Os e-mails ───────────────────────────────────────────────────────────
    # `emails` é a caixa inteira (nome, descrição, grupo, permissões, se sai
    # sempre) já com o liga-desliga desta pessoa — é dela que as duas telas
    # desenham a lista, e é por isso que um e-mail novo aparece nelas sem
    # ninguém mexer no front.
    # `email_prefs` é o que volta ao salvar: {chave: ligado}.
    # Os campos antigos (receive_*_emails, digest_enabled, reminder_enabled)
    # saíram daqui de propósito: tinham virado um segundo lugar para a mesma
    # decisão, e quem lesse um não sabia do outro.
    emails      = serializers.SerializerMethodField(read_only=True)
    email_prefs = serializers.DictField(child=serializers.BooleanField(),
                                        write_only=True, required=False)

    def get_emails(self, obj):
        return para_o_front(obj.user)

    def update(self, instance, validated_data):
        mapa = validated_data.pop('email_prefs', None)
        if mapa is not None:
            instance.emails_desligados = aplicar_mapa(instance, mapa)
            instance.save(update_fields=['emails_desligados'])
        return super().update(instance, validated_data)

    class Meta:
        model  = CalendarPreference
        fields = ['time_format', 'digest_frequency', 'digest_send_hour', 'calendar_fontes',
                  'reminder_days_before', 'emails', 'email_prefs',
                  'send_hour', 'side_panel_enabled', 'side_panel_position',
                  'contract_create_layout', 'contract_edit_layout', 'contract_review_open_mode',
                  'dashboard_currencies', 'dashboard_chart_range', 'dashboard_list_statuses', 'lamina_recent_colors',
                  'lamina_favorite_patterns', 'lamina_recent_patterns', 'lamina_favorite_recommended',
                  'lamina_favorite_themes',
                  'itinerary_tab_order', 'contract_tab_order', 'drive_columns',
                  'nav_order', 'nav_hidden', 'nav_groups', 'nav_mode', 'table_columns', 'gallery_columns',
                  'guias_vistos', 'guia_oferta',
                  'list_rows_per_page',
                  'map_style',
                  'voucher_tab_colors', 'lamina_prompt', 'slides_prompt', 'copy_presets']

    def validate_gallery_columns(self, value):
        # Nº de colunas fixas da grade da Galeria. 0 = legado (o front cai no
        # padrão). 1..60 = quantidade escolhida. Trava no intervalo por segurança.
        try:
            n = int(value)
        except (TypeError, ValueError):
            return 0
        return max(0, min(60, n))

    def validate_list_rows_per_page(self, value):
        # Linhas por página na impressão da lista de passageiros. 35 é o padrão
        # e o MÁXIMO: é o aperto que a folha A4 deitada suporta com letra que
        # ainda se lê (ver `ESPACO_DA_LISTA` no front). Abaixo de 10 a linha
        # passa de 1,7 cm e a tabela vira uma escada de faixas vazias. Trava no
        # intervalo em vez de recusar: o que chega fora dele é tela antiga ou
        # dedo pesado, e perder a preferência por isso não ajuda ninguém.
        try:
            n = int(value)
        except (TypeError, ValueError):
            return 35
        return max(10, min(35, n))

    # ── Presets do "Copiar dados" da lista de passageiros ───────────────────
    # O que o servidor NÃO faz aqui: conferir se cada chave de campo existe. O
    # catálogo é do front e muda com a tela; guardar uma chave que sumiu é
    # inofensivo (o pop-up ignora o que não conhece), enquanto recusá-la aqui
    # faria um deploy do front apagar os presets de todo mundo em silêncio. O
    # que ele faz é o que protege o banco: tipo, tamanho e quantidade.
    MAX_PRESETS = 30
    MAX_CAMPOS = 120
    FORMATOS_DE_COPIA = ('linhas', 'tabela', 'valores')

    def _lista_de_chaves(self, valor):
        if not isinstance(valor, list):
            return []
        limpas = []
        for x in valor:
            if isinstance(x, str) and 0 < len(x) <= 60 and x not in limpas:
                limpas.append(x)
        return limpas[:self.MAX_CAMPOS]

    def validate_copy_presets(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('Formato inválido.')
        saida = []
        for item in value[:self.MAX_PRESETS]:
            if not isinstance(item, dict):
                continue
            nome = (item.get('nome') or '').strip() if isinstance(item.get('nome'), str) else ''
            campos = self._lista_de_chaves(item.get('campos'))
            totais = self._lista_de_chaves(item.get('totais'))
            # Preset sem nome não tem como ser clicado, e sem nada dentro não
            # copiaria coisa alguma: nos dois casos é lixo, não preferência.
            if not nome or not (campos or totais):
                continue
            formato = item.get('formato')
            saida.append({
                'nome': nome[:40],
                'campos': campos,
                'totais': totais,
                'formato': formato if formato in self.FORMATOS_DE_COPIA else 'linhas',
            })
        return saida

    def validate_voucher_tab_colors(self, value):
        # Dict {status: '#RRGGBB'} para as abas dos vouchers. Só chaves conhecidas
        # e hex válido; chave ausente = cor padrão do tema no front.
        import re
        allowed = {'geral', 'em_edicao', 'publicado', 'finalizado'}
        hexre = re.compile(r'^#?([0-9a-fA-F]{6})$')
        if not isinstance(value, dict):
            raise serializers.ValidationError('Formato inválido.')
        out = {}
        for k, c in value.items():
            if k in allowed and isinstance(c, str) and hexre.match(c.strip()):
                out[k] = '#' + c.strip().lstrip('#').upper()
        return out

    # Chaves aceitas do pop-up "Prompt da lâmina com IA" e os valores válidos de
    # cada uma. É uma LISTA FECHADA de propósito: a preferência é de interface, não
    # um saco de JSON livre — chave desconhecida é descartada em silêncio (o front
    # pode ganhar opções novas sem quebrar o que já está salvo).
    LAMINA_PROMPT_OPCOES = {
        # 'retrato' = feed 4:5 e 'story' = reels/stories 9:16 (nomes de origem,
        # mantidos para não invalidar o que os usuários já têm salvo).
        'formato':    {'a4', 'retrato', 'feed34', 'quadrado', 'story', 'personalizado'},
        'direcao':    {'editorial', 'premium', 'promocional', 'imersivo', 'colagem',
                       'cultural', 'minimalista', 'vibrante'},
        'composicao': {'unica', 'principal_secundarias', 'mosaico', 'auto'},
        'densidade':  {'essencial', 'equilibrada', 'detalhada'},
        'chamada':    {'destino', 'data', 'preco', 'diferencial', 'auto'},
        'paleta':     {'institucional', 'institucional_destino', 'foto', 'personalizada'},
        'incModo':    {'auto', 'manual', 'todas'},
        'precoModo':  {'nenhum', 'original', 'brl'},
        'taxaTipo':   {'avista', 'parcelado'},
    }
    LAMINA_PROMPT_CONTEUDO = {'nome', 'datas', 'destinos', 'saidas', 'tipo', 'destaques',
                              'inclusoes', 'hospedagem', 'transporte', 'campanha',
                              'preco', 'taxas', 'condicoes', 'logo', 'agencia', 'rodape'}

    SLIDES_PROMPT_OPCOES = {
        'formato':      {'wide', 'classico', 'vertical', 'a4'},
        'publico':      {'cliente', 'agencia', 'grupo', 'redes'},
        'tom':          {'comercial', 'informativo', 'sofisticado', 'leve'},
        'profundidade': {'enxuto', 'padrao', 'completo'},
        'entrega':      {'roteiro', 'markdown', 'html', 'canva'},
        'idioma':       {'pt', 'en', 'es'},
    }
    SLIDES_PROMPT_SECOES = {'capa', 'resumo', 'destinos', 'destaques', 'dia_a_dia', 'hospedagem',
                            'transporte', 'saidas', 'inclusoes', 'nao_inclui', 'preco',
                            'condicoes', 'documentos', 'dicas', 'encerramento'}

    def validate_slides_prompt(self, value):
        """Só o que a tela oferece entra. Chave ou valor desconhecido é
        DESCARTADO em silêncio: a preferência é conforto, não dado de negócio —
        recusar o PATCH inteiro por causa de uma chave estranha faria a tela
        parar de salvar por um detalhe que não muda nada."""
        if not isinstance(value, dict):
            raise serializers.ValidationError('Formato inválido.')
        out = {}
        for chave, aceitos in self.SLIDES_PROMPT_OPCOES.items():
            v = value.get(chave)
            if isinstance(v, str) and v in aceitos:
                out[chave] = v
        secoes = value.get('secoes')
        if isinstance(secoes, dict):
            out['secoes'] = {k: bool(v) for k, v in secoes.items() if k in self.SLIDES_PROMPT_SECOES}
        return out

    def validate_lamina_prompt(self, value):
        import re
        if not isinstance(value, dict):
            raise serializers.ValidationError('Formato inválido.')
        hexre = re.compile(r'^#?([0-9a-fA-F]{6})$')
        out = {}
        for chave, aceitos in self.LAMINA_PROMPT_OPCOES.items():
            v = value.get(chave)
            if isinstance(v, str) and v in aceitos:
                out[chave] = v
        for chave in ('cor1', 'cor2'):
            c = value.get(chave)
            if isinstance(c, str) and hexre.match(c.strip()):
                out[chave] = '#' + c.strip().lstrip('#').upper()
        # Agência para quem a lâmina é personalizada (id do cadastro). Guardamos
        # só o id — nome, contatos e logo vêm do cadastro na hora de montar o texto,
        # então uma agência editada/apagada nunca deixa dado velho no prompt.
        ag = value.get('agencia')
        if isinstance(ag, int) and not isinstance(ag, bool) and ag > 0:
            out['agencia'] = ag
        conteudo = value.get('conteudo')
        if isinstance(conteudo, dict):
            out['conteudo'] = {k: bool(v) for k, v in conteudo.items() if k in self.LAMINA_PROMPT_CONTEUDO}
        # Medida do formato "Personalizado": largura/altura na unidade escolhida
        # (px, mm, cm ou polegada) + DPI + o resultado em pixels que o pop-up de
        # tamanho já calculou. Medida incompleta ou fora de faixa é descartada.
        tam = value.get('tamanho')
        if isinstance(tam, dict) and tam.get('unidade') in {'px', 'mm', 'cm', 'in'}:
            try:
                larg, alt = float(tam.get('larg')), float(tam.get('alt'))
                w, h = int(tam.get('w')), int(tam.get('h'))
                dpi = int(tam.get('dpi') or 300)
            except (TypeError, ValueError):
                pass
            else:
                if larg > 0 and alt > 0 and 1 <= w <= 60000 and 1 <= h <= 60000 and 1 <= dpi <= 2400:
                    out['tamanho'] = {'unidade': tam['unidade'], 'larg': round(larg, 3),
                                      'alt': round(alt, 3), 'w': w, 'h': h, 'dpi': dpi}
        return out

    def validate_lamina_recent_colors(self, value):
        # Lista de '#RRGGBB' (máx. 16, sem repetição, mais recente primeiro).
        import re
        hexre = re.compile(r'^#?([0-9a-fA-F]{6})$')
        out, seen = [], set()
        for c in (value if isinstance(value, list) else []):
            if not isinstance(c, str) or not hexre.match(c.strip()):
                continue
            v = '#' + c.strip().lstrip('#').upper()
            if v in seen:
                continue
            seen.add(v)
            out.append(v)
            if len(out) >= 16:
                break
        return out

    def _clean_keys(self, value, cap=80):
        # Lista de chaves curtas (estampa/paleta), sem repetição, mantendo a ordem.
        out, seen = [], set()
        for k in (value if isinstance(value, list) else []):
            if isinstance(k, str) and k.strip() and k not in seen and len(k) <= 40:
                seen.add(k); out.append(k[:40])
            if len(out) >= cap:
                break
        return out

    def validate_lamina_favorite_patterns(self, value):
        return None if value is None else self._clean_keys(value)

    def validate_lamina_recent_patterns(self, value):
        return self._clean_keys(value, cap=16)

    def validate_lamina_favorite_recommended(self, value):
        return None if value is None else self._clean_keys(value)

    def validate_lamina_favorite_themes(self, value):
        return None if value is None else self._clean_keys(value)

    def validate_dashboard_currencies(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('Formato inválido.')
        try:
            return [int(v) for v in value]
        except (TypeError, ValueError):
            raise serializers.ValidationError('IDs de moeda inválidos.')

    def validate_dashboard_list_statuses(self, value):
        # Subconjunto de {'ongoing','aberta','fechada'} (status das listas no card).
        allowed = {'ongoing', 'aberta', 'fechada'}
        if not isinstance(value, list):
            raise serializers.ValidationError('Formato inválido.')
        return [v for v in dict.fromkeys(value) if v in allowed]

    def validate_itinerary_tab_order(self, value):
        # Lista de chaves de aba (strings). Guardamos como veio; o front ignora
        # chaves desconhecidas e completa com as que faltarem.
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise serializers.ValidationError('Formato inválido.')
        return value[:40]

    def validate_nav_order(self, value):
        # Lista de rotas (strings), ex.: ['/contratos','/roteiros']. O front ignora
        # rotas desconhecidas/sem permissão e completa com as que faltarem.
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise serializers.ValidationError('Formato inválido.')
        return value[:40]

    def validate_nav_hidden(self, value):
        # Lista de rotas escondidas (strings).
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise serializers.ValidationError('Formato inválido.')
        return value[:40]

    def validate_table_columns(self, value):
        """Dict {tableId: [{key: str, on: bool}, ...]}. Guardamos só o essencial.

        O TETO ERA 30 E O SISTEMA JÁ TEM 29 TABELAS configuráveis
        (`Uni_Front/src/utils/tableColumns.js::TABLE_CATALOGS`). Quem mexesse
        nas colunas de mais de trinta perderia as excedentes em silêncio — e
        descobriria isso reabrindo a tabela e vendo as colunas de volta ao
        padrão, sem mensagem nenhuma. O teto existe contra payload absurdo, não
        contra uso normal: 200 deixa folga para o sistema dobrar de tamanho
        antes de alguém precisar pensar nisso de novo.
        """
        if not isinstance(value, dict):
            raise serializers.ValidationError('Formato inválido.')
        out = {}
        for table_id, cols in list(value.items())[:200]:
            if not isinstance(table_id, str) or not isinstance(cols, list):
                continue
            clean = []
            for item in cols[:40]:
                if isinstance(item, dict) and isinstance(item.get('key'), str):
                    clean.append({'key': item['key'], 'on': bool(item.get('on', True))})
            out[table_id] = clean
        return out

    def validate_drive_columns(self, value):
        # Lista de {key: str, on: bool}. Guardamos só o essencial.
        if not isinstance(value, list):
            raise serializers.ValidationError('Formato inválido.')
        out = []
        for item in value[:20]:
            if isinstance(item, dict) and isinstance(item.get('key'), str):
                out.append({'key': item['key'], 'on': bool(item.get('on', True))})
        return out

    def _validate_hour(self, value):
        if not (0 <= value <= 23):
            raise serializers.ValidationError('Horário inválido (0–23).')
        return value

    def validate_send_hour(self, value):
        return self._validate_hour(value)

    def validate_digest_send_hour(self, value):
        return self._validate_hour(value)

    def validate_reminder_days_before(self, value):
        if value < 0 or value > 30:
            raise serializers.ValidationError('Informe um valor entre 0 e 30 dias.')
        return value


class EmailLogListSerializer(serializers.ModelSerializer):
    email_type_display = serializers.CharField(source='get_email_type_display', read_only=True)

    class Meta:
        model  = EmailLog
        fields = ['id', 'sent_at', 'to', 'subject', 'email_type', 'email_type_display', 'success',
                  'status', 'delivered_at', 'opened_at']


class EmailLogDetailSerializer(serializers.ModelSerializer):
    email_type_display = serializers.CharField(source='get_email_type_display', read_only=True)

    class Meta:
        model  = EmailLog
        fields = ['id', 'sent_at', 'to', 'subject', 'email_type', 'email_type_display', 'success', 'html_body',
                  'status', 'delivered_at', 'opened_at']


class CalendarEventSerializer(serializers.ModelSerializer):
    """O evento criado à mão, de ida e volta.

    `created_by_id`/`created_by_name` e `editable` são calculados: quem pode
    mexer é quem criou (ou o superusuário), e o front usa isso para decidir
    entre mostrar o botão de editar ou só a ficha do evento."""
    created_by_id   = serializers.IntegerField(source='created_by.id', read_only=True)
    created_by_name = serializers.SerializerMethodField(read_only=True)
    editable        = serializers.SerializerMethodField(read_only=True)

    def get_created_by_name(self, obj):
        u = obj.created_by
        return (u.get_full_name() or u.username) if u else ''

    def get_editable(self, obj):
        user = self.context.get('request').user if self.context.get('request') else None
        return bool(user and (user.is_superuser or obj.created_by_id == user.id))

    def validate(self, data):
        """As duas regras de sanidade do intervalo — o resto é opcional mesmo.
        `self.instance` entra na conta para o PATCH parcial não escapar delas."""
        date       = data.get('date',       getattr(self.instance, 'date', None))
        end_date   = data.get('end_date',   getattr(self.instance, 'end_date', None))
        start_time = data.get('start_time', getattr(self.instance, 'start_time', None))
        end_time   = data.get('end_time',   getattr(self.instance, 'end_time', None))
        if end_date and date and end_date < date:
            raise serializers.ValidationError({'end_date': 'O fim não pode vir antes do começo.'})
        if start_time and end_time and (not end_date or end_date == date) and end_time <= start_time:
            raise serializers.ValidationError({'end_time': 'O horário de término precisa ser depois do início.'})
        return data

    class Meta:
        model  = CalendarEvent
        fields = ['id', 'title', 'kind', 'visibility', 'date', 'end_date',
                  'start_time', 'end_time', 'location', 'description',
                  'created_by_id', 'created_by_name', 'editable', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
