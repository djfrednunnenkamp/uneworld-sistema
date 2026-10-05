import sys
from pathlib import Path
from decouple import config

# RODANDO A SUÍTE DE TESTES? O runner do Django troca o backend de e-mail do
# próprio Django por um de memória, mas o envio transacional deste sistema sai
# pela API do Resend (HTTP) — que o runner não intercepta. Sem esta bandeira, um
# `manage.py test` mandava e-mail DE VERDADE para os endereços dos testes (e
# alguns são reais, como operacional02@uneworld.com.br, que aparece no teste do
# e-mail que pertence ao cargo). Ver users_api/email_service.py::_send.
TESTING = 'test' in sys.argv or any(a.startswith('test') for a in sys.argv[1:2])

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY')

DEBUG = config('DEBUG', default=False, cast=bool)

ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='localhost,127.0.0.1').split(',')

# Libera a EXCLUSÃO DEFINITIVA (purge) de itens da lixeira — destrutiva e
# irreversível. Mesmo habilitada, só superusuário pode usar. Manter False em
# produção; ligar só quando precisar limpar de vez (ex.: fase de teste).
ALLOW_HARD_DELETE = config('ALLOW_HARD_DELETE', default=False, cast=bool)

# ── Chave de criptografia do 2FA (segredo do aplicativo autenticador) ─────────
# O segredo TOTP de cada usuário é gravado cifrado (Fernet). A chave é PRÓPRIA,
# separada da SECRET_KEY: trocar a SECRET_KEY derruba sessões e assinaturas de
# tudo, e a chave do segundo fator precisa poder girar sozinha.
#
# Gerar uma chave:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
#
# Rotação sem parada: ponha a chave NOVA na frente, separada por vírgula, e
# mantenha a antiga até rodar `python manage.py rotate_totp_key`:
#   TOTP_ENCRYPTION_KEY=<nova>,<antiga>
#
# Sem a variável, o sistema NÃO deixa de subir: ele deriva uma chave da
# SECRET_KEY e avisa (aviso `core.W900` no `manage.py check` e no log do
# servidor). Derrubar o startup inteiro por causa dela foi o que aconteceu no
# servidor de teste — o entrypoint roda `migrate` com `set -e`, o Django nem
# carregava as configurações, e o container ficava reiniciando sem que nada
# além do 2FA precisasse daquela chave.
#
# A chave derivada entra SEMPRE no fim da lista, mesmo quando há chave
# configurada: assim, quem subiu sem a variável e configurou o 2FA continua
# conseguindo entrar depois que a chave de verdade for publicada (o segredo
# antigo ainda abre, e o `rotate_totp_key` regrava tudo com a nova).
def _chave_derivada_da_secret_key():
    """Última linha de defesa — determinística, para reiniciar o servidor não
    invalidar o 2FA de ninguém."""
    import base64
    import hashlib

    return base64.urlsafe_b64encode(
        hashlib.sha256(f'totp-dev:{SECRET_KEY}'.encode()).digest()).decode()


def _totp_keys():
    bruto = config('TOTP_ENCRYPTION_KEY', default='')
    chaves = [k.strip() for k in bruto.split(',') if k.strip()]
    # A primeira cifra; as demais só decifram (ver users_api/twofa.py).
    return [*chaves, _chave_derivada_da_secret_key()]


# Sem chave publicada, o 2FA funciona com a derivada — mas ela morre junto com a
# SECRET_KEY. Quem administra o servidor precisa saber disso; ver `core/checks.py`.
TOTP_KEY_CONFIGURADA = bool(config('TOTP_ENCRYPTION_KEY', default='').strip())

TOTP_ENCRYPTION_KEYS = _totp_keys()
# Nome que o aplicativo autenticador mostra ao lado da conta.
TOTP_ISSUER = config('TOTP_ISSUER', default='UneWorld')

INSTALLED_APPS = [
    'daphne',               # deve vir antes de staticfiles para substituir runserver
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'whitenoise.runserver_nostatic',
    'rest_framework',
    'corsheaders',
    'users_api',
    'passengers',
    'agencies',
    'fornecedores',
    'trips',
    'dashboard',
    'config_api',
    'audit',
    'agenda',
    'contracts',
    'itineraries',
    'contacts',
    'trainings',
    'sitecontent',
    'leads',
    'curriculos',
    'laminas',
    'drive',
    'vouchers',
    'channels',
    'financeiro',
    'reservations',
]

# Drive (documentos na nuvem): por padrão os arquivos são PRIVADOS (só o dono vê).
# Se DRIVE_SUPERUSER_ACCESS=True, o superusuário também pode ver/abrir os arquivos
# de todos os usuários.
DRIVE_SUPERUSER_ACCESS = config('DRIVE_SUPERUSER_ACCESS', default=False, cast=bool)

MIDDLEWARE = [
    # GZip primeiro: comprime a resposta final (JSON grande de listagens cai
    # 3-10×). Não há nginx na frente do Daphne em produção, então a compressão
    # precisa acontecer aqui. Versão própria: só conteúdo textual — o middleware
    # do Django comprimiria também PDF/imagem/vídeo, onde só gasta CPU e ainda
    # remove o Content-Length (ver core/middleware.py).
    'core.middleware.TextOnlyGZipMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    # Recusa pelo Content-Length o envio grande demais nas portas públicas que
    # recebem arquivo, antes de o corpo ser lido. DEPOIS do CORS: o 413 precisa
    # sair com o cabeçalho do site, senão o formulário não vê o motivo.
    'core.middleware.TetoDoCorpoNasPortasPublicasMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    # Renova a expiração deslizante da sessão no máximo 1×/5min (ver
    # SESSION_SAVE_EVERY_REQUEST abaixo) — precisa vir DEPOIS do SessionMiddleware.
    'core.middleware.SlidingSessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    # DEPOIS da autenticação: precisa de request.user resolvido para saber se
    # aquela conta está sob exigência de segundo fator.
    'core.middleware.TwoFactorRequiredMiddleware',
    'audit.middleware.AuditMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Por último (é o mais perto da view, e o primeiro a ver a exceção): em
    # DESENVOLVIMENTO, traduz "no such column: …" para "rode o migrate" quando
    # — e só quando — há migração pendente. Em produção não faz nada.
    'core.middleware.BancoAtrasDoCodigoMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'
ASGI_APPLICATION  = 'core.asgi.application'

REDIS_HOST = config('REDIS_HOST', default='')

if REDIS_HOST:
    CHANNEL_LAYERS = {
        'default': {
            # PubSub em vez do RedisChannelLayer (baseado em listas/BRPOP): o uso
            # aqui é só broadcast (group_send p/ o dashboard), e o layer de listas
            # cospe "Timeout reading from redis" periódico nas conexões WS ociosas.
            # O PubSub usa pub/sub nativo (sem BRPOP bloqueante) e não tem esse ruído.
            'BACKEND': 'channels_redis.pubsub.RedisPubSubChannelLayer',
            'CONFIG': {
                'hosts': [(REDIS_HOST, config('REDIS_PORT', default=6379, cast=int))],
            },
        }
    }
else:
    # Sem Redis (dev local): só funciona com um único processo, pois os grupos de
    # WebSocket (ex: dashboard) não são compartilhados entre workers/réplicas.
    CHANNEL_LAYERS = {
        'default': {
            'BACKEND': 'channels.layers.InMemoryChannelLayer',
        }
    }

DB_ENGINE = config('DB_ENGINE', default='sqlite')

if DB_ENGINE == 'postgresql':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': config('DB_NAME', default='uneworld'),
            'USER': config('DB_USER', default='postgres'),
            'PASSWORD': config('DB_PASSWORD', default=''),
            'HOST': config('DB_HOST', default='localhost'),
            'PORT': config('DB_PORT', default='5432'),
            # Sem isto o Django abre uma conexão TCP+auth NOVA no Postgres a
            # cada request (o banco de produção é externo ao container — a
            # latência do connect é real). Persistir por 60 s elimina esse
            # custo fixo; o health check evita reutilizar conexão morta.
            'CONN_MAX_AGE': config('DB_CONN_MAX_AGE', default=60, cast=int),
            'CONN_HEALTH_CHECKS': True,
        }
    }
elif DB_ENGINE == 'mysql':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': config('DB_NAME', default='uneworld'),
            'USER': config('DB_USER', default='root'),
            'PASSWORD': config('DB_PASSWORD', default=''),
            'HOST': config('DB_HOST', default='localhost'),
            'PORT': config('DB_PORT', default='3306'),
            'OPTIONS': {'charset': 'utf8mb4'},
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                # SQLite só permite um escritor por vez. O `timeout` faz a segunda
                # thread ESPERAR em vez de falhar de imediato — mas esperar não
                # bastava: no modo de journal padrão ('delete'), uma escrita longa
                # (importar milhares de linhas, excluir em massa) bloqueia até as
                # LEITURAS, e o sistema inteiro trava — foi o que derrubou o
                # agendador de câmbio e o /api/users/me/ no meio de uma importação.
                'timeout': 30,
                # WAL: leitor não espera escritor, escritor não espera leitor. É a
                # diferença entre "o sistema fica lento enquanto grava" e "o
                # sistema para". `synchronous=NORMAL` é o par recomendado do WAL
                # (o log basta para a integridade; sem ele, um fsync por escrita).
                'init_command': (
                    'PRAGMA journal_mode=WAL;'
                    'PRAGMA synchronous=NORMAL;'
                    'PRAGMA foreign_keys=ON;'
                ),
                # Toma o bloqueio de escrita já ao abrir a transação. Sem isto, a
                # transação começa como leitura e "sobe" para escrita no meio — e
                # se outra já tiver subido, o SQLite recusa na hora, sem esperar
                # pelo timeout.
                'transaction_mode': 'IMMEDIATE',
            },
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'pt-br'
TIME_ZONE = 'America/Sao_Paulo'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# --- Armazenamento de mídia PÚBLICA no S3 (django-storages) ---------------------
# Imagens públicas (logos, imagens/vídeos de roteiro, avatares, fotos, vouchers) vão
# DIRETO pro S3 — não ocupam o disco do servidor. Documentos SENSÍVEIS continuam no
# storage 'default' (local + views autenticadas). Se S3_BUCKET/credenciais estiverem
# vazios (dev), 'public_media' cai no filesystem local — nada quebra.
AWS_ACCESS_KEY_ID       = config('AWS_ACCESS_KEY_ID', default='')
AWS_SECRET_ACCESS_KEY   = config('AWS_SECRET_ACCESS_KEY', default='')
AWS_S3_REGION_NAME      = config('AWS_REGION', default='us-east-2')
AWS_STORAGE_BUCKET_NAME = config('S3_BUCKET', default='')
S3_PUBLIC_PREFIX        = config('S3_PREFIX', default='').strip('/')
_USE_S3_PUBLIC = bool(AWS_STORAGE_BUCKET_NAME and AWS_ACCESS_KEY_ID)

# --- Publicar o site (uneworld-lp) a partir do painel ----------------------------
# O site é estático e só lê a intranet no BUILD — editar conteúdo aqui não muda
# nada no ar sozinho. `sitecontent.views.publish_site` dispara o rebuild+deploy via
# `workflow_dispatch` do GitHub Actions. PAT precisa dos escopos `repo`+`workflow`.
# Sem GITHUB_TOKEN/GITHUB_LP_REPO no .env, o botão de publicar fica indisponível
# (501) — salvar continua funcionando normalmente.
GITHUB_TOKEN      = config('GITHUB_TOKEN', default='')
GITHUB_LP_REPO    = config('GITHUB_LP_REPO', default='PersonalizeIT/uneworld-lp')
GITHUB_LP_WORKFLOW = config('GITHUB_LP_WORKFLOW', default='frontend-build-deploy.yml')
GITHUB_LP_BRANCH  = config('GITHUB_LP_BRANCH', default='master')

STORAGES = {
    # Documentos SENSÍVEIS (docs de passageiro/roteiro, contratos, Drive, assinatura
    # do CEO) — filesystem local, servidos só por views autenticadas (A-11).
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}

if _USE_S3_PUBLIC:
    STORAGES['public_media'] = {
        'BACKEND': 'storages.backends.s3.S3Storage',
        'OPTIONS': {
            'access_key': AWS_ACCESS_KEY_ID,
            'secret_key': AWS_SECRET_ACCESS_KEY,
            'bucket_name': AWS_STORAGE_BUCKET_NAME,
            'region_name': AWS_S3_REGION_NAME,
            'location': S3_PUBLIC_PREFIX,   # ex.: uneworld/intranet/images/prod
            # Host REGIONAL fixo nas URLs (senão o django-storages gera o global
            # 's3.amazonaws.com', que não bate com a CSP do front). Determinístico.
            'custom_domain': f'{AWS_STORAGE_BUCKET_NAME}.s3.{AWS_S3_REGION_NAME}.amazonaws.com',
            'querystring_auth': False,      # URLs públicas limpas (sem assinatura)
            'default_acl': None,            # bucket usa policy pública no prefixo (ACLs off)
            'file_overwrite': False,
            # Nome dos objetos é único (uuid) e o conteúdo nunca muda depois de
            # gravado — cache imutável de 1 ano evita o navegador re-baixar as
            # imagens a cada visita. Só afeta uploads NOVOS.
            'object_parameters': {'CacheControl': 'public, max-age=31536000, immutable'},
        },
    }
else:
    STORAGES['public_media'] = {'BACKEND': 'django.core.files.storage.FileSystemStorage'}

# ── Processamento de vídeo da Galeria (FFmpeg) ──────────────────────────────────
# Vídeos enviados à Galeria são NORMALIZADOS (H.264/yuv420p/faststart, timestamps
# reconstruídos) para tocar em qualquer navegador, e ganham uma thumbnail real.
# Precisa dos binários ffmpeg/ffprobe no PATH (ou caminho absoluto abaixo). Sem
# eles, o upload é aceito mas o registro fica 'failed' com mensagem clara.
# Aceita FFMPEG_BINARY/FFPROBE_BINARY (caminho absoluto explícito) OU FFMPEG_BIN
# (nome no PATH). Útil quando o processo Django foi iniciado com um PATH diferente
# do terminal (ex.: ffmpeg em ~/.local/bin e o systemd/daphne sem esse dir).
FFMPEG_BIN  = config('FFMPEG_BINARY',  default=config('FFMPEG_BIN',  default='ffmpeg'))
FFPROBE_BIN = config('FFPROBE_BINARY', default=config('FFPROBE_BIN', default='ffprobe'))
# Tempos-limite (segundos) por etapa — protegem contra vídeos maliciosos/travados.
FFPROBE_TIMEOUT   = config('FFPROBE_TIMEOUT',   default=60,   cast=int)
FFMPEG_TIMEOUT    = config('FFMPEG_TIMEOUT',    default=1800, cast=int)  # 30 min p/ vídeos longos
THUMBNAIL_TIMEOUT = config('THUMBNAIL_TIMEOUT', default=120,  cast=int)
# Taxa de quadros-alvo da normalização (CFR) quando a origem tem timestamps ruins.
VIDEO_TARGET_FPS  = config('VIDEO_TARGET_FPS',  default=30, cast=int)
VIDEO_MAX_HEIGHT  = config('VIDEO_MAX_HEIGHT',  default=1080, cast=int)  # não amplia; só limita p/ baixo
VIDEO_CRF         = config('VIDEO_CRF',         default=23, cast=int)
VIDEO_PRESET      = config('VIDEO_PRESET',      default='medium')
# Fallback WebM (VP9/Opus): navegadores/players Linux sem decoder H.264 tocam esta
# versão. É gerada ADICIONALMENTE ao MP4 (não o substitui). Se falhar, o vídeo ainda
# fica 'ready' (MP4 continua servindo). Desligue com VIDEO_MAKE_WEBM=0.
# WebM = **VP8/Vorbis** (não VP9/Opus): decodifica no GStreamer PADRÃO do Ubuntu
# (plugins-good/base), que todo Ubuntu tem — VP9/Opus exigem plugins-bad/opus, nem
# sempre presentes. Comprovado com gst-discoverer (VP9 → "Missing plugins" no stock).
VIDEO_MAKE_WEBM   = config('VIDEO_MAKE_WEBM',   default=True, cast=bool)
VIDEO_VP8_CRF     = config('VIDEO_VP8_CRF',     default=10, cast=int)    # 4..63 (menor = melhor)
VIDEO_VP8_BITRATE = config('VIDEO_VP8_BITRATE', default='1M')            # teto de bitrate do VP8
VIDEO_VP8_CPU_USED= config('VIDEO_VP8_CPU_USED',default=2,  cast=int)    # 0=melhor/lento … 5=rápido
VIDEO_VP8_DEADLINE= config('VIDEO_VP8_DEADLINE',default='good')          # 'good' | 'realtime'
VIDEO_WEBM_TIMEOUT= config('VIDEO_WEBM_TIMEOUT',default=3600, cast=int)  # VP8 é lento (até 1h)
# Processar numa THREAD de fundo logo após o upload (dev/prod sem worker dedicado).
# NÃO bloqueia a requisição — o upload responde na hora (status 'processing') e a
# conversão roda em paralelo. Desligue (0) para processar SÓ pelo comando
# `manage.py reprocess_videos` (cron/worker externo). Ver VIDEO_PROCESS_MODE p/ o
# nome explícito. (Alias mantido por compatibilidade.)
VIDEO_PROCESS_MODE = config('VIDEO_PROCESS_MODE', default='thread')  # 'thread' | 'off'
VIDEO_PROCESS_INLINE = config('VIDEO_PROCESS_INLINE', default=(VIDEO_PROCESS_MODE != 'off'), cast=bool)
# Um vídeo em 'processing' sem heartbeat há mais que isto é considerado ABANDONADO
# (thread/processo morreu). Baseado em heartbeat, não na duração total — vídeos
# grandes podem demorar, mas precisam continuar emitindo sinal de vida.
VIDEO_STUCK_HEARTBEAT_SECONDS = config('VIDEO_STUCK_HEARTBEAT_SECONDS', default=120, cast=int)
VIDEO_MAX_PROCESSING_ATTEMPTS = config('VIDEO_MAX_PROCESSING_ATTEMPTS', default=3, cast=int)
# ── Exportação avançada (sob demanda) ──────────────────────────────────────────
# Gera outros formatos/codecs sob demanda, com CACHE por config. Não gera tudo
# antecipadamente. Ajuste limites conforme a CPU do servidor.
VIDEO_EXPORT_TIMEOUT      = config('VIDEO_EXPORT_TIMEOUT',      default=3600, cast=int)  # por conversão
VIDEO_EXPORT_EXPIRY_DAYS  = config('VIDEO_EXPORT_EXPIRY_DAYS',  default=7,    cast=int)  # cache
VIDEO_EXPORT_MAX_PER_USER = config('VIDEO_EXPORT_MAX_PER_USER', default=3,    cast=int)  # simultâneas/usuário
VIDEO_EXPORT_MAX_TOTAL    = config('VIDEO_EXPORT_MAX_TOTAL',    default=6,    cast=int)  # simultâneas global
VIDEO_AV1_CPU_USED        = config('VIDEO_AV1_CPU_USED',        default=6,    cast=int)  # AV1 é lento

# ── OnlyOffice Document Server (edição de Office na aba Observações do roteiro) ──
# Vazio = integração desligada (o front mostra baixar/visualizar em vez de editar).
ONLYOFFICE_DS_URL      = config('ONLYOFFICE_DS_URL', default='')       # URL pública do DS (ex.: http://localhost:8080)
ONLYOFFICE_JWT_SECRET  = config('ONLYOFFICE_JWT_SECRET', default='')   # segredo compartilhado com o DS
ONLYOFFICE_BACKEND_URL = config('ONLYOFFICE_BACKEND_URL', default='')  # URL do Django alcançável PELO container do DS

# O host do ONLYOFFICE_BACKEND_URL entra sozinho no ALLOWED_HOSTS.
#
# ===== POR QUE ISTO NÃO PODE FICAR A CARGO DO .env =====
# O Document Server chama o Django pelo NOME DO SERVIÇO do compose
# ("http://backend:8000"), então o cabeçalho Host das requisições dele é
# "backend:8000". Se "backend" não estiver no ALLOWED_HOSTS, o Django responde
# 400 (DisallowedHost) ANTES de qualquer view — e todas as pontas caem juntas:
#
#   GET  /api/drive/oo-download/  -> 400  → o editor mostra "Erro ao baixar arquivo"
#   POST /api/drive/<id>/callback/ -> 400 → "O documento não pode ser gravado"
#
# Foi exatamente o que aconteceu na produção da UneWorld em 10/09/2026: o
# ALLOWED_HOSTS tinha os domínios públicos, "localhost" e "127.0.0.1", e o
# editor abria sem nunca carregar nem salvar. Nada no .env sugeria que o nome
# interno do serviço também precisava estar lá — quem escreve ALLOWED_HOSTS
# pensa em quem acessa DE FORA, e este é um chamador de dentro da rede do
# compose.
#
# Derivar o host de uma URL que o próprio administrador já configurou não afrouxa
# nada: é o mesmo endereço que o Django manda o DS usar. Se aquela URL está
# errada, a integração já não funciona por outros motivos.
if ONLYOFFICE_BACKEND_URL:
    from urllib.parse import urlparse as _urlparse

    _oo_host = (_urlparse(ONLYOFFICE_BACKEND_URL).hostname or '').strip()
    if _oo_host and _oo_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_oo_host)

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Cache — usado pelo rate limiting (A-04). Com Redis (produção/multi-worker) o
# limite é compartilhado entre processos/réplicas; sem Redis (dev) cai no cache
# em memória do processo, que já basta localmente.
if REDIS_HOST:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': f"redis://{REDIS_HOST}:{config('REDIS_PORT', default=6379, cast=int)}/1",
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'uneworld-throttle',
        }
    }

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    # Sessão expirada/ausente → 401 (e não o 403 padrão do SessionAuthentication),
    # para o front distinguir "faça login de novo" de "sem permissão".
    'EXCEPTION_HANDLER': 'core.drf_exceptions.exception_handler',
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    # ScopedRateThrottle nativo fica como default global mas é INOFENSIVO: só
    # limita views que definem throttle_scope (nenhuma view interna define), então
    # os endpoints normais não são afetados. Os endpoints públicos sensíveis usam
    # throttles próprios por IP (core.throttling) via @throttle_classes.
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'login': '5/min',
        # Segunda etapa do login e operações do 2FA. A verificação é mais frouxa
        # que o login por IP (um escritório inteiro sai pelo mesmo IP e todo
        # mundo digita o código), mas o desafio em si só aceita 5 erros antes de
        # ser queimado — o limite duro é por desafio, não por IP.
        'twofa_verify': '20/min',
        'twofa_manage': '10/min',
        'password_reset': '5/hour',
        # Conferir o token de um link (redefinir senha, convite) tem escopo
        # PRÓPRIO: essa checagem roda ao abrir a página, sem ninguém pedir, e
        # dividir a cota com "pedir redefinição" travava quem só recarregou a
        # tela. Ver core/throttling.py::TokenValidationRateThrottle.
        'token_validate': '60/hour',
        'invite': '10/hour',
        'webhook': '60/min',
        # Porta pública do cliente (envio de documento). Ver DocumentRequest:
        # o limite que protege de verdade é o de erros POR PEDIDO (5 queimam).
        # Tentar a senha de um link público. Ver `LinkPublicoSenhaRateThrottle`.
        'link_publico_senha': '10/min',
        'doc_request': '20/min',
        'doc_request_submit': '10/hour',
        'doc_request_foto': '40/hour',
        # Formulário de contato do site público. Generoso o bastante para uma
        # agência inteira atrás do mesmo IP mandar alguns contatos no dia, e
        # baixo o bastante para não virar caixa de spam.
        'lead_submit': '20/hour',
        # "Trabalhe conosco". Mais apertado que o lead porque aqui sobe ARQUIVO:
        # ninguém se candidata cinco vezes por hora, e o custo de cada envio no
        # disco é bem maior que o de uma linha de contato.
        'curriculo_submit': '5/hour',
    },
}

# Em produção a API só fala JSON. Sem isto, qualquer acesso com Accept: text/html
# (bot, navegador direto) renderiza a Browsable API — templates + formulários
# caros — no processo único do Daphne. Em DEBUG ela continua disponível.
if not DEBUG:
    REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES'] = [
        'rest_framework.renderers.JSONRenderer',
    ]

DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024  # 15 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024  # 15 MB

# Logging por módulo (A-15) — substitui os print() espalhados. Handler de console
# no nível INFO: erros/avisos aparecem; o "e-mail simulado" fica em DEBUG (não
# vaza destinatário em produção). Ajuste o nível por LOG_LEVEL no .env se precisar.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'standard': {'format': '[%(asctime)s] %(levelname)s %(name)s: %(message)s'},
    },
    'filters': {
        # Silencia o CancelledError de cliente que desconecta no meio da requisição.
        'skip_client_cancelled': {'()': 'core.logging_filters.SkipClientCancelled'},
        # 501 ("este servidor não faz isso") é estado previsto, não erro: vira INFO.
        'nao_implementado': {'()': 'core.logging_filters.NaoImplementadoNaoEhErro'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'standard',
                    'filters': ['skip_client_cancelled', 'nao_implementado']},
    },
    'root': {'handlers': ['console'], 'level': config('LOG_LEVEL', default='INFO')},
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
    },
}

CORS_ALLOWED_ORIGINS = config(
    'CORS_ALLOWED_ORIGINS',
    default='http://localhost:5173,http://127.0.0.1:5173'
).split(',')

CORS_ALLOW_CREDENTIALS = True

# Headers customizados que o front envia (além dos padrão do corsheaders). Sem isto,
# uma requisição cross-origim com 'X-Audit-Source' é bloqueada no preflight CORS — o
# que fazia a listagem/import falhar no deploy em domínio separado (localmente, via
# proxy same-origin, não passa por CORS, então funcionava).
from corsheaders.defaults import default_headers   # noqa: E402
CORS_ALLOW_HEADERS = (*default_headers, 'x-audit-source')

# O SITE PÚBLICO (uneworld-lp) posta leads e currículos direto do navegador do
# visitante. Ele NÃO entra em CORS_ALLOWED_ORIGINS: com CORS_ALLOW_CREDENTIALS e o
# cookie de sessão em `.uneworld.com.br`, qualquer script rodando no site leria a
# API inteira com a sessão de um funcionário logado. A origem do site só é aceita
# nas portas públicas — ver `core/cors_do_site.py`.
SITE_PUBLIC_ORIGINS = [o.strip() for o in config(
    'SITE_PUBLIC_ORIGINS',
    default='https://uneworld.com.br,https://www.uneworld.com.br,https://d1c8czizd18mlr.cloudfront.net',
).split(',') if o.strip()]

# Onde o site público está no ar — base do link de PRÉVIA do roteiro
# (`itineraries/previa_no_site.py`). Enquanto o domínio não vira, é o CloudFront.
SITE_PREVIEW_URL = config('SITE_PREVIEW_URL', default='https://d1c8czizd18mlr.cloudfront.net').rstrip('/')

RESEND_API_KEY  = config('RESEND_API_KEY', default='')
RESEND_WEBHOOK_SECRET = config('RESEND_WEBHOOK_SECRET', default='')
RESEND_FROM     = config('RESEND_FROM_EMAIL', default='UneWorld Turismo <noreply@uneworld.com.br>')
# A BASE DOS LINKS QUE SAEM POR E-MAIL (redefinir senha, convite). A barra do
# fim é tirada aqui, uma vez: os links são montados com f'{FRONTEND_URL}/rota' e
# um "https://site.com/" no .env produzia "https://site.com//redefinir-senha" —
# que alguns servidores e clientes de e-mail tratam como outro endereço.
FRONTEND_URL    = config('FRONTEND_URL', default='http://localhost:5173').rstrip('/')
BACKEND_URL          = config('BACKEND_URL',          default='')
EMAIL_PREVIEW_ENABLED = config('EMAIL_PREVIEW_ENABLED', default='True') == 'True'

# --- E-mail SMTP (fallback quando NÃO houver RESEND_API_KEY) ---------------------
# O envio transacional usa Resend por padrão (agenda/email_service.py). Se RESEND_API_KEY
# estiver vazio E EMAIL_HOST preenchido, o envio cai pro SMTP do Django (ex.: Mailgun).
# Sem nenhum dos dois, o e-mail é apenas simulado/logado. Não muda produção (que usa Resend).
EMAIL_BACKEND       = config('EMAIL_BACKEND', default='django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST          = config('EMAIL_HOST', default='')
EMAIL_PORT          = config('EMAIL_PORT', default=587, cast=int)
EMAIL_USE_TLS       = config('EMAIL_USE_TLS', default=True, cast=bool)
EMAIL_USE_SSL       = config('EMAIL_USE_SSL', default=False, cast=bool)
EMAIL_HOST_USER     = config('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
EMAIL_TIMEOUT       = config('EMAIL_TIMEOUT', default=15, cast=int)
# Remetente do SMTP. Tem que ser de um domínio autorizado no provedor (Mailgun),
# por isso NÃO cai no RESEND_FROM (que é @uneworld.com.br) — usa o próprio usuário SMTP.
EMAIL_FROM          = config('EMAIL_FROM', default='') or EMAIL_HOST_USER

# ── Pipeline central de IMAGEM (core/images.py) ──────────────────────────────
# Todo upload de imagem do sistema (avatar, logos, fotos, galeria, lâminas,
# mídia de hotel/barco, voucher…) é validado pelo CONTEÚDO real, tem os
# metadados removidos e é convertido para WebP. Estes limites são globais.
IMAGE_UPLOAD_MAX_BYTES = config('IMAGE_UPLOAD_MAX_BYTES', default=25 * 1024 * 1024, cast=int)
IMAGE_MAX_PIXELS       = config('IMAGE_MAX_PIXELS',       default=50_000_000, cast=int)
IMAGE_MAX_INPUT_SIDE   = config('IMAGE_MAX_INPUT_SIDE',   default=20_000, cast=int)
# Qualidade do WebP: 88 preserva bem fotografia de destino (o material da
# operadora) sem inflar o arquivo. Sobe para 92+ se quiser ainda mais fidelidade.
IMAGE_WEBP_QUALITY     = config('IMAGE_WEBP_QUALITY',     default=88, cast=int)
IMAGE_WEBP_METHOD      = config('IMAGE_WEBP_METHOD',      default=5, cast=int)
# Lado maior da imagem final no preset 'photo' (galeria/roteiro/destino).
IMAGE_MAX_DIMENSION    = config('IMAGE_MAX_DIMENSION',    default=4000, cast=int)

MAXMIND_ACCOUNT_ID  = config('MAXMIND_ACCOUNT_ID', default='')
MAXMIND_LICENSE_KEY = config('MAXMIND_LICENSE_KEY', default='')

# Autentique — assinatura digital. SANDBOX cria documentos de teste (sem valor
# jurídico, sem consumir créditos). DELIVERY: email (padrão) | whatsapp | sms.
# WEBHOOK_SECRET protege o endpoint público que a Autentique chama ao concluir.
AUTENTIQUE_API_TOKEN      = config('AUTENTIQUE_API_TOKEN', default='')
AUTENTIQUE_SANDBOX        = config('AUTENTIQUE_SANDBOX', default=True, cast=bool)
AUTENTIQUE_DELIVERY       = config('AUTENTIQUE_DELIVERY', default='email')
AUTENTIQUE_WEBHOOK_SECRET = config('AUTENTIQUE_WEBHOOK_SECRET', default='')

# ── Verificação do contrato assinado (QR) ─────────────────────────────────────
# No upload do contrato assinado (físico), confere pelos QR de cada página se é
# ESTE contrato, na versão atual, com todas as páginas na ordem. Ligado por
# padrão; desligue com CONTRACT_QR_VERIFY=False (aceita o upload sem conferir).
CONTRACT_QR_VERIFY = config('CONTRACT_QR_VERIFY', default=True, cast=bool)

# ── Retenção dos logs de auditoria (poda automática pelo agendador) ───────────
# Idade máxima, em DIAS, para manter cada tipo de log. Vazio/ausente = infinito
# (guarda para sempre, até acabar o armazenamento).
#  - NAVIGATION: navegação/movimento (páginas visitadas + login/logout).
#  - CHANGE: mudanças no banco (criação/edição/exclusão de registros).
def _retention_days(key):
    raw = config(key, default='')
    try:
        n = int(str(raw).strip())
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None
AUDIT_NAVIGATION_RETENTION_DAYS = _retention_days('AUDIT_NAVIGATION_RETENTION_DAYS')
AUDIT_CHANGE_RETENTION_DAYS     = _retention_days('AUDIT_CHANGE_RETENTION_DAYS')

GEOIP_DB_PATH = BASE_DIR / 'geoip_db' / 'GeoLite2-City.mmdb'
CORS_EXPOSE_HEADERS = ['Content-Disposition']

CSRF_TRUSTED_ORIGINS = config(
    'CSRF_TRUSTED_ORIGINS',
    default='http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000'
).split(',')


def _enderecos_desta_maquina():
    """Os IPv4 desta máquina na rede local.

    Em desenvolvimento, outro computador do escritório abre o sistema pelo IP
    desta máquina (http://192.168.x.x:5173). Aí o navegador manda
    `Origin: http://192.168.x.x:5173`, o proxy do Vite reescreve o Host para
    `localhost:8000`, e o Django vê origem e host diferentes: toda GRAVAÇÃO cai
    em 403 de CSRF. A tela abre, e nada salva.

    O endereço vivia escrito à mão no `.env`; quando o roteador deu outro IP
    para a máquina, tudo parou de salvar de novo — e o erro não diz isso. Aqui
    os endereços são descobertos a cada boot, então trocar de IP não quebra
    nada.
    """
    import socket

    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    # O IP da rota de saída — pega o da interface certa quando a máquina tem
    # várias (Wi-Fi + docker + VPN). Não abre conexão nenhuma: UDP não conecta.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('10.255.255.255', 1))
            ips.add(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith('127.'))


if DEBUG:
    """Desenvolvimento: a máquina é o servidor da sala, não um host público.

    ALLOWED_HOSTS livre e as origens desta máquina (nas portas do front, do
    backend e do preview) confiáveis para CSRF e CORS. Em produção nada disso
    vale — lá as listas continuam vindo do ambiente, fechadas."""
    ALLOWED_HOSTS = ['*']
    # O proxy do Vite manda o host original em X-Forwarded-Host (xfwd). Sem
    # confiar nele, `build_absolute_uri` devolveria as URLs de imagem com
    # "localhost:8000" — que no computador do colega é a máquina dele. Só em
    # desenvolvimento: em produção quem manda esse cabeçalho é o nginx, e a
    # configuração de lá continua como está.
    USE_X_FORWARDED_HOST = True
    _origens_locais = [
        f'http://{ip}:{porta}'
        for ip in _enderecos_desta_maquina()
        for porta in (5173, 4173, 8000)
    ]
    CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([*CSRF_TRUSTED_ORIGINS, *_origens_locais]))
    # Mesmo motivo no CORS: quem abre pelo IP faz as chamadas a partir dele.
    CORS_ALLOWED_ORIGINS = list(dict.fromkeys([*CORS_ALLOWED_ORIGINS, *_origens_locais]))

# Atrás do nginx/Cloudflare (modo "Flexible": HTTPS público, HTTP simples até o
# servidor), o Django só sabe que a conexão original era HTTPS através deste
# cabeçalho — sem isso, cookies "secure" e o redirect de HTTPS funcionam errado.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Nº de proxies confiáveis à frente do Django (nginx=1; Cloudflare→nginx=2). Usado
# por core.throttling.client_ip para extrair o IP real do X-Forwarded-For a partir
# da direita, sem confiar no item forjável da esquerda (anti-bypass de rate-limit).
TRUSTED_PROXY_COUNT = config('TRUSTED_PROXY_COUNT', default=1, cast=int)

# Cookies só por HTTPS. Default seguro (True em produção). Para testar por HTTP
# puro (ex.: acesso por IP sem TLS) defina SESSION_COOKIE_SECURE=False no .env —
# senão o navegador nem guarda o cookie de sessão e o login não "cola".
SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=not DEBUG, cast=bool)
CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=not DEBUG, cast=bool)

# Expiração de sessão. O default do Django é 2 SEMANAS fixas — demais para um ERP
# com PII (CPF/RG/passaporte): um cookie roubado ou navegador esquecido fica válido
# por 14 dias. Aqui: timeout de INATIVIDADE (o prazo renova a cada request enquanto
# a pessoa usa, mas expira após SESSION_COOKIE_AGE parado). Ajustável por env.
SESSION_COOKIE_AGE = config('SESSION_COOKIE_AGE', default=60 * 60 * 12, cast=int)  # 12h
# O timeout de INATIVIDADE continua valendo, mas sem regravar a sessão no banco
# em TODO request (era 1 UPDATE por GET). O SlidingSessionMiddleware renova a
# expiração no máximo a cada 5 min — mesmo comportamento, com granularidade de
# minutos em vez de por-request.
# `/api/auth/` (django.contrib.auth.urls) existe para o fluxo de sessão do
# Django. Sem destino de saída, o `logout` RENDERIZA a página "você saiu" do
# admin — e uma página HTML no meio da API é resposta errada para quem chamou
# por JSON, além de quebrar quando os estáticos ainda não foram coletados (é o
# que fazia dois testes de sessão estourarem 500). Com destino, ele responde um
# redirecionamento seco e some com o template.
LOGOUT_REDIRECT_URL = '/'

SESSION_SAVE_EVERY_REQUEST = False
# A sessão continua no BANCO (backend padrão). Não use 'cached_db' aqui: o
# backend de cache do Django propaga exceção de conexão ao GRAVAR a sessão, ou
# seja, uma queda do Redis derrubaria o login e qualquer request que renove a
# sessão — hoje o Redis só afeta rate-limit e WebSocket, e essa fronteira deve
# continuar assim. O ganho real veio de acabar com o UPDATE por request (acima),
# não da leitura via cache.

# ── Hardening HTTP (auditoria IDS — A-06) ──────────────────────────────────────
# Proteções que valem para QUALQUER ambiente (não dependem de HTTPS):
SECURE_CONTENT_TYPE_NOSNIFF = True          # impede sniffing de MIME type
SESSION_COOKIE_HTTPONLY = True              # cookie de sessão inacessível via JS
SESSION_COOKIE_SAMESITE = 'Lax'             # mitiga CSRF cross-site
CSRF_COOKIE_SAMESITE = 'Lax'

# Domínio dos cookies de sessão/CSRF. Em deploy cross-subdomínio (front e back em
# subdomínios distintos do MESMO domínio — ex.: uneworld-intranet... e
# backend-uneworld-intranet...), defina o domínio-pai (ex.: ".uneworld.com.br")
# para o cookie ser compartilhado entre os dois e o CSRF-token ser legível pelo
# front. Vazio (None) = comportamento padrão do Django (cookie preso ao host).
# Isso continua same-site (SameSite=Lax funciona), pois compartilham o mesmo
# domínio registrável.
# Vazio = None (cookie preso ao host — obrigatório ao acessar por IP, pois não dá
# para prender cookie a um domínio-pai quando o host é um IP).
SESSION_COOKIE_DOMAIN = config('SESSION_COOKIE_DOMAIN', default='') or None
CSRF_COOKIE_DOMAIN = config('CSRF_COOKIE_DOMAIN', default='') or None

# Redirect forçado para HTTPS + HSTS. Default: ligado em produção (DEBUG=False).
# Para testar por HTTP puro (acesso por IP sem TLS), defina SECURE_SSL_REDIRECT=False
# no .env — senão o Django devolve 301 para https:// e o teste por HTTP quebra.
# O redirect respeita o SECURE_PROXY_SSL_HEADER acima, então não entra em loop
# quando o TLS termina no proxy (Cloudflare/NPM).
SECURE_SSL_REDIRECT = config('SECURE_SSL_REDIRECT', default=not DEBUG, cast=bool)
if SECURE_SSL_REDIRECT:
    SECURE_HSTS_SECONDS = 31536000          # 1 ano
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # O healthcheck do Docker bate em http://127.0.0.1:8000/healthz SEM passar pelo
    # proxy (logo, sem X-Forwarded-Proto: https), então o SecurityMiddleware o
    # redirecionaria (301) e o container ficaria "unhealthy". Isenta /healthz do
    # redirect — é público e não trafega dado sensível. (Padrão matched contra
    # request.path sem a barra inicial.)
    #
    # Mesma questão para o OnlyOffice Document Server: ele chama o backend por HTTP
    # interno (ONLYOFFICE_BACKEND_URL=http://backend:8000), sem TLS e sem o header
    # X-Forwarded-Proto: https. Sem isentar, o 301→https quebraria o download do
    # documento (view assinada) e o callback de salvar (que não seguem redirect).
    # Endpoints protegidos por token/assinatura JWT — não abrem nada extra.
    SECURE_REDIRECT_EXEMPT = [
        r'^healthz$',
        r'^api/drive/oo-download/$',
        r'^api/drive/\d+/callback/$',
        r'^api/itineraries/documents/oo-download/$',
        r'^api/itineraries/documents/\d+/callback/$',
    ]

# ── Monitoramento de erros (Sentry) — OPCIONAL ────────────────────────────────
# Ativa só quando SENTRY_DSN está definido (e fora de DEBUG). O import é protegido:
# se a lib não estiver instalada, não quebra o boot — apenas não reporta.
SENTRY_DSN = config('SENTRY_DSN', default='')
if SENTRY_DSN and not DEBUG:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[DjangoIntegration()],
            traces_sample_rate=config('SENTRY_TRACES_SAMPLE_RATE', default=0.0, cast=float),
            send_default_pii=False,          # não envia dados de usuário/PII ao Sentry
            environment=config('SENTRY_ENVIRONMENT', default='production'),
        )
    except Exception:
        pass
