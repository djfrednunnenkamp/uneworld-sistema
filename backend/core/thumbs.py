"""MINIATURAS SOB DEMANDA — a mesma foto, no tamanho em que ela vai aparecer.

O problema (medido em 23/09/2026, a pedido do Fred: "as imagens demoram"): a
galeria de um roteiro baixava **5,1 MB em 52 arquivos** para desenhar cartões de
poucos centímetros. Toda imagem do sistema é guardada em até 4000 px de lado
(`core.images.PRESETS['photo']`) porque é dela que sai o PDF comercial e o zoom
do pop-up — mas a grade não precisa de nada disso. Uma capa de 700 KB entrava
num cartão de 150 px: trinta vezes mais bytes do que a tela usa.

Aqui a mesma imagem ganha versões pequenas, geradas na primeira vez que alguém
pede e guardadas ao lado do original (`_thumbs/<largura>/<hash>.webp`, no mesmo
storage público). A partir daí é um arquivo estático como qualquer outro.

DECISÕES QUE IMPORTAM

· LARGURAS FECHADAS (160/320/640/1280). Aceitar qualquer número deixaria
  qualquer visitante mandar o servidor gerar mil variações da mesma foto — é
  trabalho de CPU e espaço em disco a pedido de quem chama.

· ALLOWLIST DE PASTAS. Este endpoint LÊ ARQUIVO a partir de um caminho que vem
  do cliente, então ele só enxerga as pastas de mídia PÚBLICA (capa de roteiro,
  logo, avatar…). Documento de passageiro, contrato assinado e arquivo do Drive
  vivem no storage `default` e saem só por view autenticada — não podem virar
  miniatura por um parâmetro de URL. Sem essa lista, o recorte de tamanho seria
  um proxy de leitura para o disco inteiro.

· O ORIGINAL NUNCA É SUBSTITUÍDO. A miniatura é um arquivo A MAIS. O PDF, o
  download e o zoom continuam indo no arquivo cheio — encolher o original
  pouparia espaço e estragaria o material comercial.

· CACHE IMUTÁVEL. O nome da miniatura sai do hash do caminho de origem, que já é
  um uuid: o conteúdo nunca muda para a mesma URL. Então ela vai com
  `max-age=31536000, immutable` e o navegador não pergunta de novo.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import posixpath
import re

from django.core.files.base import ContentFile
from django.http import FileResponse, Http404, HttpResponseBadRequest
from PIL import Image
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from core.images import convert_to_webp, normalize_image
from core.storages import public_media_storage

logger = logging.getLogger(__name__)

#: Os tamanhos que o sistema serve. A tela pede o que precisa e arredonda para
#: cima — 1280 cobre a imagem grande do pop-up sem chegar perto dos 4000 px do
#: original.
LARGURAS = (160, 320, 640, 1280)

#: As pastas de mídia PÚBLICA (ver `core/storages.py`). Tudo o que não está aqui
#: — passengers, passenger_docs, contracts, drive, curriculos, audit_* — é
#: sensível e sai só por view autenticada, nunca por este caminho.
PASTAS_PUBLICAS = frozenset({
    'agencies', 'ai', 'airlines', 'avatars', 'boats', 'branding', 'buses',
    'cabines', 'contacts', 'hotels', 'itineraries', 'operating', 'sitecontent',
    'terrestres', 'trainings', 'vouchers',
})

#: Um pedaço de caminho aceitável: letras, números, ponto, hífen e sublinhado.
#: Os nomes do sistema são uuid em hexa — nada aqui recusa arquivo legítimo.
SEGMENTO_SIMPLES = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')

#: O que vale a pena encolher. WebP/JPEG/PNG sim; vídeo, PDF e GIF animado não
#: passam por aqui (o vídeo já tem a própria miniatura, feita no upload).
EXTENSOES = frozenset({'.webp', '.jpg', '.jpeg', '.png'})


def largura_valida(pedida) -> int:
    """A menor largura da lista que atende ao pedido (o maior, se passar de todas)."""
    try:
        n = int(pedida)
    except (TypeError, ValueError):
        return LARGURAS[1]
    for w in LARGURAS:
        if n <= w:
            return w
    return LARGURAS[-1]


def caminho_de_origem(src: str) -> str | None:
    """Valida o caminho pedido e devolve o caminho relativo dentro do storage.

    Recusa (devolvendo None) o que não for um arquivo de imagem numa pasta
    pública: caminho absoluto, `..`, pasta fora da lista, extensão de outro
    tipo. É a fronteira de segurança do endpoint — tudo o mais aqui é
    desempenho.
    """
    if not src or not isinstance(src, str):
        return None
    limpo = src.strip().lstrip('/')
    if limpo.startswith('media/'):
        limpo = limpo[len('media/'):]
    limpo = posixpath.normpath(limpo)
    partes = limpo.split('/')
    # Cada pedaço do caminho tem de ser um nome simples. Os nossos são uuid em
    # hexa mais a extensão, então esta regra não recusa nada de verdade — e
    # recusa tudo o que tenta ser outra coisa: `..`, barra invertida, byte nulo
    # e o `%2F` de quem escapa duas vezes contando que alguém decodifique
    # depois (foi o caso que o teste pegou).
    if len(partes) < 2 or partes[0] not in PASTAS_PUBLICAS:
        return None
    if not all(SEGMENTO_SIMPLES.fullmatch(p) for p in partes):
        return None
    if os.path.splitext(limpo)[1].lower() not in EXTENSOES:
        return None
    return limpo


def caminho_da_miniatura(origem: str, largura: int) -> str:
    """Onde a miniatura mora. O hash do caminho de origem mantém o nome curto e
    estável, e evita recriar a árvore de pastas dentro de `_thumbs`."""
    marca = hashlib.sha256(origem.encode('utf-8')).hexdigest()[:24]
    return f'_thumbs/{largura}/{marca}.webp'


def miniatura_em_storage(storage, origem: str, largura: int) -> str | None:
    """Gera (se ainda não existe) a miniatura de `origem` DENTRO de `storage`, e
    devolve o caminho dela.

    O storage é parâmetro porque o sistema tem dois, e a miniatura tem de ficar
    no MESMO que o original: imagem pública vai para o bucket público, e
    documento de passageiro fica no storage privado, saindo só pela view
    autenticada que já serve o documento. Uma miniatura de RG no bucket público
    seria um vazamento com aparência de otimização.

    Falha de geração devolve None em vez de estourar: a tela cai na imagem
    original, que é grande mas correta — uma foto que não aparece é pior do que
    uma foto pesada.
    """
    destino = caminho_da_miniatura(origem, largura)
    try:
        if storage.exists(destino):
            return destino
    except Exception:  # pragma: no cover - storage remoto instável
        pass

    try:
        with storage.open(origem, 'rb') as fh:
            bruto = fh.read()
    except Exception:
        return None

    try:
        img = Image.open(io.BytesIO(bruto))
        img.load()
        # `normalize_image` já reduz proporcionalmente e nunca amplia: uma foto
        # de 120 px pedida em 640 continua com 120 px, e não um borrão esticado.
        img = normalize_image(img, max_dim=largura)
        dados = convert_to_webp(img)
    except Exception:
        logger.warning('miniatura: não consegui processar %s', origem, exc_info=True)
        return None

    try:
        storage.save(destino, ContentFile(dados))
    except Exception:  # pragma: no cover - corrida entre dois pedidos iguais
        logger.info('miniatura: não consegui guardar %s', destino, exc_info=True)
        if not storage.exists(destino):
            return None
    return destino


def gerar_miniatura(origem: str, largura: int) -> str | None:
    """A miniatura de uma imagem PÚBLICA (o caminho já validado por
    `caminho_de_origem`)."""
    return miniatura_em_storage(public_media_storage(), origem, largura)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def thumb(request):
    """`GET /api/thumb/?src=itineraries/<arquivo>.webp&w=320`.

    Devolve a imagem no tamanho pedido. Sempre entrega os BYTES (não redireciona
    para o storage): um 302 para o S3 trocaria a origem no meio do caminho, e o
    navegador exige credenciais diferentes para cada origem — é a regra que o
    front resolve em `utils/mediaPolicy.js`, e ela não sobrevive a um desvio.
    """
    origem = caminho_de_origem(request.GET.get('src'))
    if not origem:
        return HttpResponseBadRequest('Caminho de imagem inválido.')
    largura = largura_valida(request.GET.get('w'))

    destino = gerar_miniatura(origem, largura)
    storage = public_media_storage()
    # Não deu para gerar: entrega o original. A tela mostra a foto certa, só
    # mais pesada — e o log acima registra o que falhou.
    alvo = destino or origem
    try:
        fh = storage.open(alvo, 'rb')
    except Exception:
        raise Http404
    resp = FileResponse(fh, content_type='image/webp' if destino else None)
    resp['Cache-Control'] = 'public, max-age=31536000, immutable'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp
