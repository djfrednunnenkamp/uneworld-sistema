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
from django.http import FileResponse, Http404, HttpResponse, HttpResponseBadRequest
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
    'cabines', 'contacts', 'fornecedores', 'hotels', 'itineraries', 'operating',
    'sitecontent', 'terrestres', 'trainings', 'vouchers',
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


#: Quanto tempo o servidor guarda a lembrança de que uma miniatura já existe.
#: Ela é imutável (o nome sai do hash do caminho de origem), então a lembrança
#: nunca fica errada — o prazo existe só para a memória não crescer sem fim.
HORAS_DA_LEMBRANCA = 24


def _chave_da_lembranca(storage, destino: str) -> str:
    """A chave inclui ONDE o arquivo mora.

    Sem isso, dois storages diferentes (o bucket e o disco, ou dois prefixos de
    ambiente) dividiriam a mesma lembrança, e um "existe" de um faria o outro
    apontar para um arquivo que não está lá. Não é hipótese: foi o que a suíte
    de testes mostrou na primeira versão — cada teste com a sua pasta
    temporária, todos com a mesma chave.
    """
    onde = str(getattr(storage, 'location', '') or getattr(storage, 'bucket_name', '') or '')
    return f'thumb-existe:{onde}:{destino}'


def _ja_existe(storage, destino: str) -> bool:
    """A miniatura já está lá?

    A pergunta ao S3 é uma ida à rede (um HEAD), e ela acontecia em TODA
    requisição de TODA imagem — numa tela com cinquenta fotos, cinquenta idas
    só para confirmar o que já se sabia. A resposta "existe" é guardada na
    memória do servidor: como o arquivo é imutável, ela nunca envelhece mal.
    Só o "sim" é lembrado — o "não" muda assim que alguém gera a miniatura.
    """
    from django.core.cache import cache
    if cache.get(_chave_da_lembranca(storage, destino)):
        return True
    try:
        existe = storage.exists(destino)
    except Exception:  # pragma: no cover - storage remoto instável
        return False
    if existe:
        _lembrar(storage, destino)
    return existe


def _lembrar(storage, destino: str) -> None:
    from django.core.cache import cache
    cache.set(_chave_da_lembranca(storage, destino), True, HORAS_DA_LEMBRANCA * 3600)


def _esquecer(storage, destino: str) -> None:
    """A lembrança se desfaz sozinha quando se mostra errada.

    Uma miniatura apagada à mão do bucket deixaria o servidor apontando para o
    vazio até o prazo vencer. Quando o arquivo não abre, a memória vai junto e
    a próxima requisição gera tudo de novo.
    """
    from django.core.cache import cache
    cache.delete(_chave_da_lembranca(storage, destino))


def _endereco_publico(storage, caminho: str) -> str | None:
    """O endereço PÚBLICO do arquivo, quando ele tem um (S3).

    No desenvolvimento o storage é o disco e `url()` devolve um caminho
    relativo (`/media/...`), que não serve para desviar ninguém — aí volta
    None e o servidor entrega os bytes, como sempre fez.
    """
    try:
        endereco = storage.url(caminho)
    except Exception:  # pragma: no cover - storage sem url()
        return None
    return endereco if isinstance(endereco, str) and endereco.startswith(('http://', 'https://')) else None


def _pasta_do_cache() -> str:
    """Onde ficam as cópias locais das miniaturas.

    É um CACHE: pode ser apagado a qualquer momento sem perder nada — o
    original e a miniatura continuam no bucket. Por isso fica fora do
    `MEDIA_ROOT` servido, num diretório só nosso.
    """
    from django.conf import settings
    padrao = os.path.join(str(getattr(settings, 'BASE_DIR', '.')), '.cache-miniaturas')
    return str(getattr(settings, 'THUMB_CACHE_DIR', padrao))


def _arquivo_no_cache(storage, destino: str) -> str:
    """O nome do arquivo no cache inclui ONDE o original mora.

    Sem isso, dois storages diferentes (o bucket de produção e o disco do
    desenvolvimento, ou dois prefixos de ambiente) dividiriam a mesma cópia, e
    um serviria a miniatura do outro. Não é hipótese: a suíte mostrou na
    primeira versão — cada teste com a sua pasta temporária, todos com o mesmo
    nome de cache. É a mesma armadilha da lembrança de "já existe".
    """
    onde = str(getattr(storage, 'location', '') or getattr(storage, 'bucket_name', '') or '')
    marca = hashlib.sha256(f'{onde}|{destino}'.encode('utf-8')).hexdigest()[:32]
    return os.path.join(_pasta_do_cache(), f'{marca}.webp')


def _guardar_no_cache(storage, destino: str, dados: bytes) -> None:
    """Melhor esforço: um cache que falha ao gravar não pode derrubar a foto."""
    try:
        caminho = _arquivo_no_cache(storage, destino)
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        provisorio = f'{caminho}.{os.getpid()}.tmp'
        with open(provisorio, 'wb') as fh:
            fh.write(dados)
        os.replace(provisorio, caminho)       # troca atômica: ninguém lê pela metade
    except Exception:  # pragma: no cover - disco cheio, permissão
        logger.info('miniatura: não consegui guardar a cópia local de %s', destino, exc_info=True)


def ler_do_cache(storage, destino: str) -> bytes | None:
    try:
        with open(_arquivo_no_cache(storage, destino), 'rb') as fh:
            return fh.read()
    except Exception:
        return None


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
    if _ja_existe(storage, destino):
        return destino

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
    _lembrar(storage, destino)
    # A CÓPIA LOCAL sai de graça aqui: os bytes já estão na memória.
    _guardar_no_cache(storage, destino, dados)
    return destino


def _abrir(storage, caminho: str):
    """O arquivo aberto, ou None — para quem chama decidir o que fazer."""
    try:
        return storage.open(caminho, 'rb')
    except Exception:
        return None


def gerar_miniatura(origem: str, largura: int) -> str | None:
    """A miniatura de uma imagem PÚBLICA (o caminho já validado por
    `caminho_de_origem`)."""
    return miniatura_em_storage(public_media_storage(), origem, largura)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def thumb(request):
    """`GET /api/thumb/?src=itineraries/<arquivo>.webp&w=320`.

    Devolve a imagem no tamanho pedido, **do lugar mais perto de quem pediu**.

    ONDE FICA CADA CÓPIA, e por quê (medido em 28/09/2026, da máquina do Fred):

      · o nosso servidor responde em ~60 ms por pedido;
      · o bucket, em `us-east-2` (Ohio), em ~198 ms — e 650 ms na PRIMEIRA
        conexão, porque é um host novo, com o aperto de mão do TLS por cima.

    O bucket é três vezes mais longe do que nós. Por isso a miniatura, depois
    de gerada uma vez, fica também no DISCO DESTE SERVIDOR, e é daí que ela
    sai: um arquivo de poucos quilobytes, lido do disco, sem ida nenhuma à
    rede. Uma versão anterior desviava o navegador para o bucket — a ideia
    (tirar o Django do caminho dos bytes) estava certa, mas a geografia
    desmentiu: desviar mandava o navegador para o ponto mais LONGE.

    O cache local é um cache de verdade: apagar a pasta não perde nada, porque
    o original e a miniatura continuam no bucket.
    """
    origem = caminho_de_origem(request.GET.get('src'))
    if not origem:
        return HttpResponseBadRequest('Caminho de imagem inválido.')
    largura = largura_valida(request.GET.get('w'))
    destino = caminho_da_miniatura(origem, largura)

    def responder(dados: bytes):
        resp = HttpResponse(dados, content_type='image/webp')
        resp['Cache-Control'] = 'public, max-age=31536000, immutable'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    # 1. A CÓPIA LOCAL — o caminho de quase todos os pedidos.
    storage = public_media_storage()
    dados = ler_do_cache(storage, destino)
    if dados:
        return responder(dados)

    # 2. Não está aqui: gera (ou busca no bucket) e guarda para a próxima.
    gerado = gerar_miniatura(origem, largura)
    if gerado:
        dados = ler_do_cache(storage, destino)
        if dados:
            return responder(dados)
        fh = _abrir(storage, gerado)
        if fh is not None:
            with fh:
                dados = fh.read()
            _guardar_no_cache(storage, destino, dados)
            return responder(dados)
        # A LEMBRANÇA MENTIU (alguém apagou o arquivo do bucket): desfaz a
        # memória e GERA DE NOVO agora. Cair no original aqui seria devolver
        # quatro mil pixels para um cartão de poucos centímetros — exatamente
        # o que este endpoint existe para evitar.
        _esquecer(storage, gerado)
        if gerar_miniatura(origem, largura):
            dados = ler_do_cache(storage, destino)
            if dados:
                return responder(dados)

    # 3. Não deu para encolher: entrega o original. A tela mostra a foto certa,
    #    só mais pesada — e o log acima registra o que falhou.
    fh = _abrir(storage, origem)
    if fh is None:
        raise Http404
    resp = FileResponse(fh)
    resp['Cache-Control'] = 'public, max-age=31536000, immutable'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp
