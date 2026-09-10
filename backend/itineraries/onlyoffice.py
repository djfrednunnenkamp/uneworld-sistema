"""Integração com o OnlyOffice Document Server (edição de Office no navegador).

O Document Server roda à parte (Docker). O Django só:
  - gera a configuração assinada (JWT) que o editor do navegador consome;
  - recebe o callback do DS quando o documento é salvo, baixando o arquivo
    editado e sobrescrevendo o nosso.

Variáveis de ambiente (core/settings.py):
  ONLYOFFICE_DS_URL       URL pública do Document Server (ex.: http://localhost:8080)
  ONLYOFFICE_JWT_SECRET   segredo compartilhado com o DS (assina/valida os tokens)
  ONLYOFFICE_BACKEND_URL  URL do Django alcançável PELO container do DS. No
                          compose (DS e backend na mesma rede) é o nome do
                          serviço: http://backend:8000. NUNCA localhost — e
                          `host.docker.internal` só existe no Docker Desktop
                          (Windows/Mac); num servidor Linux ele não resolve, e o
                          DS responde -4 ("não consegui baixar o arquivo").
                          O DS usa essa base para baixar o arquivo e chamar o
                          callback.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import time

from django.conf import settings

logger = logging.getLogger(__name__)

# Cabeçalho de identificação nas chamadas ao Document Server.
#
# ===== POR QUE UM User-Agent EXPLÍCITO É OBRIGATÓRIO =====
# O DS da UneWorld fica atrás da Cloudflare, e ela RECUSA com 403 ("error code:
# 1010" — assinatura de navegador banida) quem chega com o User-Agent padrão do
# Python. O efeito era invisível: `render_thumbnail` engole qualquer exceção e
# devolve None, então as MINIATURAS dos documentos simplesmente não apareciam,
# sem erro em lugar nenhum. Conferido em produção em 10/09/2026: sem cabeçalho,
# 403; com este, 200.
#
# Um nome honesto passa — não é preciso fingir ser um navegador.
AGENTE_HTTP = 'UneWorld-Intranet/1.0'


def recusar_callback(motivo, **contexto):
    """Recusa o callback de salvamento REGISTRANDO o motivo.

    O protocolo do OnlyOffice espera `{"error": 1}` e mais nada — qualquer que
    seja a razão. O editor então mostra sempre a mesma frase ("O documento não
    pode ser gravado. Verifique as configurações de conexão ou entre em contato
    com o administrador"), e quem administra não tinha o que verificar: a razão
    não ficava em lugar nenhum.

    São quatro razões possíveis (documento inexistente, OnlyOffice sem
    configuração, JWT inválido, falha ao baixar o arquivo editado) e o log é o
    único lugar onde elas podem existir. `manage.py conferir_onlyoffice` confere
    as de configuração sem precisar esperar o próximo relato.
    """
    extra = ' '.join(f'{k}={v}' for k, v in contexto.items())
    logger.warning('OnlyOffice: salvamento recusado — %s%s', motivo, f' ({extra})' if extra else '')
    return {'error': 1}


# ── Mapeamento de extensão → tipo de documento do OnlyOffice ──
_WORD  = {'doc', 'docx', 'docm', 'dot', 'dotx', 'dotm', 'odt', 'ott', 'rtf', 'txt', 'fodt'}
_CELL  = {'xls', 'xlsx', 'xlsm', 'xlt', 'xltx', 'xltm', 'ods', 'ots', 'csv', 'fods'}
_SLIDE = {'ppt', 'pptx', 'pptm', 'pps', 'ppsx', 'ppsm', 'pot', 'potx', 'potm', 'odp', 'otp', 'fodp'}
_PDF   = {'pdf'}
_IMAGE = {'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'tif', 'tiff', 'heic', 'heif', 'avif'}
_EMAIL = {'eml', 'msg'}
_ARCHIVE = {'zip', 'rar', '7z', 'gz', 'tar'}
# Formatos com edição nativa completa no OnlyOffice (os legados abrem só p/ leitura).
_EDITABLE = {'docx', 'xlsx', 'pptx', 'pdf', 'csv', 'txt', 'odt', 'ods', 'odp', 'rtf'}


def file_ext(name):
    return os.path.splitext(name or '')[1].lower().lstrip('.')


def doc_kind(name):
    """Categoria amigável para o front (ícone/cor): word|excel|powerpoint|pdf|other."""
    ext = file_ext(name)
    if ext in _WORD:  return 'word'
    if ext in _CELL:  return 'excel'
    if ext in _SLIDE: return 'powerpoint'
    if ext in _PDF:   return 'pdf'
    if ext in _IMAGE: return 'image'
    if ext in _EMAIL: return 'email'
    if ext in _ARCHIVE: return 'archive'
    return 'other'


def office_document_type(name):
    """Tipo esperado pelo OnlyOffice: word|cell|slide|pdf (ou None se não suportado)."""
    ext = file_ext(name)
    if ext in _WORD:  return 'word'
    if ext in _CELL:  return 'cell'
    if ext in _SLIDE: return 'slide'
    if ext in _PDF:   return 'pdf'
    return None


def is_editable(name):
    return file_ext(name) in _EDITABLE


def is_configured():
    """A edição no navegador tem tudo de que precisa para FUNCIONAR?

    O segredo JWT entra nesta conta desde 10/09/2026, e a razão é um relato do
    cliente: o editor abria, o documento não carregava ("Erro ao baixar
    arquivo") e o salvamento era recusado ("O documento não pode ser gravado").
    Faltava só o `ONLYOFFICE_JWT_SECRET`, e sem ele as duas pontas caem:

      · o download do documento é assinado (`ds_file_url`). Sem segredo, ele
        devolve None e o chamador cai na URL crua em /media/ — que NÃO é servida
        em produção (A-11). Daí "erro ao baixar arquivo";
      · o callback de salvar exige o JWT (fail-closed). Daí "não pode ser
        gravado".

    Abrir um editor que não consegue nem ler nem gravar é pior que não abrir:
    recusando aqui, a tela mostra "a edição no navegador ainda não está
    configurada neste servidor" com o botão de baixar — que é a verdade, e é
    acionável. `manage.py conferir_onlyoffice` diz o que falta.
    """
    return bool(getattr(settings, 'ONLYOFFICE_DS_URL', '')
                and getattr(settings, 'ONLYOFFICE_BACKEND_URL', '')
                and getattr(settings, 'ONLYOFFICE_JWT_SECRET', ''))


# ── JWT HS256 (sem dependência externa) ──
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def _b64d(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + '=' * (-len(seg) % 4))


def jwt_encode(payload: dict, secret: str) -> str:
    header = _b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    body   = _b64(json.dumps(payload, separators=(',', ':')).encode())
    signing = f'{header}.{body}'
    sig = hmac.new(secret.encode(), signing.encode(), hashlib.sha256).digest()
    return f'{signing}.{_b64(sig)}'


def jwt_decode(token: str, secret: str) -> dict:
    header_b64, body_b64, sig_b64 = token.split('.')
    expected = hmac.new(secret.encode(), f'{header_b64}.{body_b64}'.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(_b64d(sig_b64), expected):
        raise ValueError('Assinatura JWT inválida.')
    return json.loads(_b64d(body_b64))


def fetch_saved_file(url: str, timeout: int = 30) -> bytes:
    """Baixa o arquivo editado que o Document Server informa no callback.

    Defesa em profundidade contra SSRF/LFI: só aceita http/https (bloqueia
    `file://`, `ftp://`, `gopher://` etc.) e NÃO segue redirects (um 30x poderia
    escapar para outro destino). Não bloqueamos IPs privados de propósito — o DS
    roda em rede interna (Docker), então o alvo legítimo É interno; a proteção
    real contra forja do `url` é a exigência do JWT no callback (fail-closed)."""
    from urllib.parse import urlparse
    import requests

    if urlparse(url).scheme not in ('http', 'https'):
        raise ValueError('Esquema de URL não permitido no callback.')
    r = requests.get(url, timeout=timeout, allow_redirects=False,
                     headers={'User-Agent': AGENTE_HTTP})
    r.raise_for_status()
    return r.content


def _backend(path: str) -> str:
    base = settings.ONLYOFFICE_BACKEND_URL.rstrip('/')
    return f'{base}{path}'


# ── Download de arquivos SENSÍVEIS para o Document Server ──
# Documentos do Drive/roteiro NÃO ficam em /media/ público (A-11): em produção
# /media/ não é servido (DEBUG=False) e o nginx bloqueia. Como o DS baixa o
# conteúdo sem sessão de usuário, servimos por uma view AllowAny autorizada por
# um token JWT curto e assinado (o MESMO segredo do editor), fail-closed.
def sign_ds_token(claims: dict, ttl: int = 3600):
    """Assina claims curtos p/ o DS baixar um arquivo. None se não houver segredo
    (dev sem OnlyOffice) — o chamador cai na URL crua do arquivo (/media/, que em
    dev É servido porque DEBUG=True)."""
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    if not secret:
        return None
    return jwt_encode({**claims, 'exp': int(time.time()) + ttl}, secret)


def verify_ds_token(token: str):
    """Valida o token de download do DS (assinatura + expiração). None = inválido."""
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    if not secret or not token:
        return None
    try:
        data = jwt_decode(token, secret)
    except Exception:
        return None
    exp = data.get('exp')
    if exp and int(time.time()) > int(exp):
        return None
    return data


def ds_file_url(view_path: str, claims: dict, ttl: int = 3600):
    """URL RELATIVA (assinada) para o DS baixar um arquivo sensível. Anexa o token
    como ?token=. None se não houver segredo — chamador usa a URL crua do arquivo."""
    token = sign_ds_token(claims, ttl)
    if token is None:
        return None
    sep = '&' if '?' in view_path else '?'
    return f'{view_path}{sep}token={token}'


def render_thumbnail(*, file_url, ext, doc_key, title, width=480, height=360):
    """Gera uma MINIATURA (PNG) da primeira página do documento usando o serviço
    de conversão do OnlyOffice (ConvertService.ashx). Devolve os bytes do PNG ou
    None se não for possível (formato não suportado, DS fora do ar, etc.).

    file_url  URL RELATIVA do arquivo no Django (o DS baixa via ONLYOFFICE_BACKEND_URL).
    doc_key   chave única/estável do conteúdo (muda quando o arquivo muda)."""
    import urllib.request
    if not is_configured() or not office_document_type(title or f'x.{ext}'):
        return None
    payload = {
        'async': False,
        'key': doc_key,
        'filetype': ext,
        'outputtype': 'png',
        'title': title or f'arquivo.{ext}',
        'url': _backend(file_url),
        # first: só a 1ª página; aspect 1 = mantém proporção dentro de width×height.
        'thumbnail': {'first': True, 'aspect': 1, 'width': width, 'height': height},
    }
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    body = dict(payload)
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json',
               'User-Agent': AGENTE_HTTP}
    if secret:
        body['token'] = jwt_encode(payload, secret)
        headers['Authorization'] = 'Bearer ' + jwt_encode({'payload': payload}, secret)
    endpoint = f'{settings.ONLYOFFICE_DS_URL.rstrip("/")}/ConvertService.ashx'
    try:
        req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode('utf-8', 'replace'))
        out_url = result.get('fileUrl')
        if not out_url:
            return None
        pedido = urllib.request.Request(out_url, headers={'User-Agent': AGENTE_HTTP})
        with urllib.request.urlopen(pedido, timeout=30) as r2:
            return r2.read()
    except Exception:
        return None


def build_editor_config(*, doc_key, edit_key, fname, file_url, callback_url, user, user_can_edit, can_comment=False, allow_download=True):
    """Monta a configuração assinada do editor OnlyOffice para QUALQUER documento
    (roteiro, Drive, etc.). Assina com JWT se houver segredo. Levanta ValueError
    se o formato não for suportado.

    doc_key   prefixo único e estável do documento (ex.: 'doc42', 'drive42') — o
              OnlyOffice identifica a sessão de edição por ele + edit_key.
    file_url  URL RELATIVA do arquivo no Django (o DS baixa via ONLYOFFICE_BACKEND_URL).
    callback_url URL RELATIVA que o DS chama ao salvar."""
    dtype = office_document_type(fname)
    if not dtype:
        raise ValueError('Formato de arquivo não suportado pelo editor.')

    ext = file_ext(fname)
    key = f'{doc_key}v{edit_key or "0"}'
    editable_file = is_editable(fname)
    can_edit = editable_file and bool(user_can_edit)
    # "Comentar" = não edita o conteúdo, mas pode inserir comentários. Editar já
    # inclui comentar. Só faz sentido em arquivos editáveis.
    allow_comment = editable_file and bool(user_can_edit or can_comment)
    config = {
        'document': {
            'fileType': ext,
            'key': key,
            'title': fname,
            'url': _backend(file_url),
            # comment/review ligados no nível "revisar" (comentar + controlar
            # alterações). edit=false + mode=edit + comment/review = modo revisão.
            'permissions': {'edit': can_edit, 'comment': allow_comment, 'review': allow_comment,
                            'download': allow_download, 'print': allow_download,
                            'copy': True, 'chat': False},
        },
        'documentType': dtype,
        'editorConfig': {
            'callbackUrl': _backend(callback_url),
            'mode': 'edit' if (can_edit or allow_comment) else 'view',
            'lang': 'pt-BR',
            'user': {'id': str(getattr(user, 'id', 'anon')), 'name': getattr(user, 'name', None) or getattr(user, 'email', 'Usuário')},
            'customization': {'forcesave': True} if allow_download else {'forcesave': True, 'download': False},
        },
    }
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    if secret:
        config['token'] = jwt_encode(config, secret)
    return {
        'api_js': f'{settings.ONLYOFFICE_DS_URL.rstrip("/")}/web-apps/apps/api/documents/api.js',
        'config': config,
    }


def editor_config(document, user):
    """Config do editor para um ItineraryDocument (documento anexado a roteiro).
    Edita só se o formato é editável E o usuário tem a permissão de editar docs."""
    fname = document.name or (document.file.name if document.file else '')
    from users_api.permissions import has_any_perm
    user_can_edit = bool(getattr(user, 'is_superuser', False) or has_any_perm(user, 'roteiros_docs_edit'))
    file_url = (ds_file_url('/api/itineraries/documents/oo-download/', {'t': 'doc', 'id': document.id})
                or document.file.url)
    return build_editor_config(
        doc_key=f'doc{document.id}', edit_key=document.edit_key, fname=fname,
        file_url=file_url, callback_url=f'/api/itineraries/documents/{document.id}/callback/',
        user=user, user_can_edit=user_can_edit,
    )
