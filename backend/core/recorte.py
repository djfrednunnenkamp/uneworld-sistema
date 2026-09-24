"""O RECORTE DO DOCUMENTO — um retângulo guardado, e não um arquivo cortado.

Pedido do Fred (24/09/2026): "eu tenho que poder cortar a foto, e isso não pode
ser destrutivo — o sistema guarda a imagem grande e, quando for expor, faz o
corte pelo metadado. Se precisar voltar, volta, sem re-renderizar o arquivo".

A diferença com o GIRO (`core/rotacao.py`) é proposital e vale explicar, porque
as duas coisas parecem a mesma e não são:

· GIRAR é CONSERTAR. Um documento deitado está errado de qualquer ângulo que se
  olhe, e a foto certa não perde nada da errada — por isso o giro entra no
  arquivo e a versão torta é apagada (guardar as duas seria guardar PII em
  dobro).

· CORTAR é ESCOLHER. O que sai do enquadramento — a mesa, a mão, metade do
  teclado — pode ser lixo hoje e a prova de que falta o verso amanhã. Cortar
  pixels é uma decisão irreversível tomada por quem só queria a foto mais
  apresentável. Então o corte é um RETÂNGULO guardado ao lado do documento, e a
  imagem inteira continua no disco.

COMO A CONTA FECHA NA PRÁTICA: quem expõe o documento (a prévia, a miniatura, o
download) pede aqui o arquivo já cortado, que é gerado na PRIMEIRA vez e fica
guardado no mesmo storage privado — igual às miniaturas (`core/thumbs.py`).
Depois disso é um arquivo estático: não há corte a cada pedido. Mudar o
retângulo gera outro arquivo (o nome sai do hash do retângulo) e o anterior fica
lá, inofensivo, servindo a quem ainda tiver a URL velha no cache.

O RETÂNGULO É EM FRAÇÕES (0 a 1) da imagem, o mesmo vocabulário do front
(`utils/recorteDaImagem.js`): assim ele não depende do tamanho em que a foto foi
desenhada na tela de quem cortou, e continua valendo se um dia o arquivo for
reduzido.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

#: A imagem inteira — o mesmo que "não há recorte".
INTEIRO = {'x': 0.0, 'y': 0.0, 'w': 1.0, 'h': 1.0}

#: O menor recorte aceito: 5% de cada lado (igual ao front). Menos que isso é um
#: toque errado na tela, não um documento.
MINIMO = 0.05

#: Quantas casas o retângulo guarda. Duas casas de um lado de 4000 px são 40 px
#: — pouco demais; seis seriam ruído de ponto flutuante virando arquivo novo a
#: cada gravação. Quatro dão precisão de meio pixel e um hash estável.
CASAS = 4


def _limitar(v, minimo=0.0, maximo=1.0):
    return max(minimo, min(maximo, v))


def normalizar(dado) -> dict:
    """O retângulo limpo, ou `{}` quando não há recorte nenhum.

    Aceita o que vem do front sem confiar nele: falta de chave, texto no lugar
    de número, valores fora da imagem, largura negativa. Tudo o que não faz
    sentido vira "sem recorte" — a imagem inteira é sempre uma resposta segura.
    """
    if not isinstance(dado, dict):
        return {}
    try:
        x = float(dado.get('x', 0))
        y = float(dado.get('y', 0))
        w = float(dado.get('w', 1))
        h = float(dado.get('h', 1))
    except (TypeError, ValueError):
        return {}
    if any(v != v for v in (x, y, w, h)):      # NaN não se compara com nada
        return {}
    x, y = _limitar(x), _limitar(y)
    w = _limitar(w, MINIMO, 1 - x)
    h = _limitar(h, MINIMO, 1 - y)
    r = {'x': round(x, CASAS), 'y': round(y, CASAS),
         'w': round(w, CASAS), 'h': round(h, CASAS)}
    return {} if e_inteiro(r) else r


def e_inteiro(r) -> bool:
    """É a imagem toda? (então não há o que cortar, e nada a guardar)"""
    if not r:
        return True
    return (r.get('x', 0) <= 0.001 and r.get('y', 0) <= 0.001
            and r.get('w', 1) >= 0.999 and r.get('h', 1) >= 0.999)


def marca(r) -> str:
    """Uma marca curta e estável do retângulo, para entrar na URL da prévia.

    Sem ela, cortar a foto não mudaria o endereço: o navegador (e a miniatura
    guardada com `max-age`) continuaria mostrando o enquadramento velho por uma
    hora, e quem acabou de cortar juraria que o botão não funcionou.
    """
    if e_inteiro(r):
        return ''
    texto = json.dumps({k: r[k] for k in ('x', 'y', 'w', 'h')}, sort_keys=True)
    return hashlib.sha256(texto.encode('utf-8')).hexdigest()[:10]


def girar_recorte(r, *, graus: int = 0, espelho: str = '') -> dict:
    """O mesmo enquadramento, depois de o ARQUIVO ser girado/espelhado.

    O giro reescreve os pixels; o recorte aponta para eles em frações. Sem
    acertar o retângulo junto, endireitar um documento cortado moveria o corte
    para outro pedaço da foto — e ninguém ligaria uma coisa à outra.

    A ordem é a de `core.rotacao.girar_arquivo`: espelha primeiro, gira depois.
    """
    r = normalizar(r)
    if not r:
        return {}
    x, y, w, h = r['x'], r['y'], r['w'], r['h']

    if espelho == 'horizontal':
        x = 1 - (x + w)
    elif espelho == 'vertical':
        y = 1 - (y + h)

    graus = int(graus or 0) % 360
    if graus == 90:        # horário: o que estava em cima vai para a direita
        x, y, w, h = 1 - (y + h), x, h, w
    elif graus == 180:
        x, y = 1 - (x + w), 1 - (y + h)
    elif graus == 270:
        x, y, w, h = y, 1 - (x + w), h, w

    return normalizar({'x': x, 'y': y, 'w': w, 'h': h})


def em_pixels(r, largura: int, altura: int) -> tuple:
    """O retângulo em pixels `(esq, topo, dir, base)`, dentro da imagem."""
    esq = int(round(_limitar(r['x']) * largura))
    topo = int(round(_limitar(r['y']) * altura))
    dir_ = min(largura, esq + max(1, int(round(r['w'] * largura))))
    base = min(altura, topo + max(1, int(round(r['h'] * altura))))
    return esq, topo, max(esq + 1, dir_), max(topo + 1, base)


def recortar_bytes(bruto: bytes, r) -> bytes:
    """A imagem cortada, no MESMO formato em que ela estava.

    O formato importa: este arquivo também é o que sai no download, com o nome
    (e a extensão) do documento. Entregar um WebP chamado `.jpg` porque era mais
    leve seria trocar um problema visível por um chato de achar.
    """
    r = normalizar(r)
    if not r:
        return bruto
    img = Image.open(io.BytesIO(bruto))
    img.load()
    # O FORMATO SE LÊ ANTES DE MEXER: `exif_transpose` (e `crop`) devolvem uma
    # imagem NOVA, e imagem nova não tem `format` — perguntar depois respondia
    # sempre "JPEG", e o PNG do documento voltava do corte como JPEG.
    formato = (img.format or 'JPEG').upper()
    # A orientação do EXIF entra antes do corte: é como a foto já aparece na
    # tela, e é sobre ela que a pessoa desenhou a moldura.
    img = ImageOps.exif_transpose(img)
    img = img.crop(em_pixels(r, img.width, img.height))

    saida = io.BytesIO()
    if formato == 'PNG':
        img.save(saida, format='PNG', optimize=True)
    elif formato == 'WEBP':
        img.save(saida, format='WEBP', quality=92, method=4)
    else:
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        img.save(saida, format='JPEG', quality=92, optimize=True)
    return saida.getvalue()


def caminho_do_recorte(origem: str, r) -> str:
    """Onde a versão cortada mora, ao lado do original e no mesmo storage.

    O nome sai do hash de ORIGEM + RETÂNGULO: dois enquadramentos diferentes são
    dois arquivos, e voltar para um de antes reaproveita o que já existe em vez
    de cortar de novo.
    """
    ext = os.path.splitext(origem)[1].lower() or '.jpg'
    chave = hashlib.sha256(f'{origem}|{marca(r)}'.encode('utf-8')).hexdigest()[:24]
    return f'_recortes/{chave}{ext}'


def recorte_em_storage(storage, origem: str, r) -> str | None:
    """Gera (uma vez) o arquivo cortado dentro de `storage` e devolve o caminho.

    `None` quando não há recorte ou quando não deu para cortar — e aí quem
    chamou serve o original. Uma foto inteira é pior do que a cortada, mas é
    muito melhor do que um erro na tela de quem só queria ver o documento.
    """
    r = normalizar(r)
    if not r:
        return None
    destino = caminho_do_recorte(origem, r)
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
        cortado = recortar_bytes(bruto, r)
    except Exception:
        logger.warning('recorte: não consegui cortar %s', origem, exc_info=True)
        return None

    try:
        storage.save(destino, ContentFile(cortado))
    except Exception:  # pragma: no cover - corrida entre dois pedidos iguais
        logger.info('recorte: não consegui guardar %s', destino, exc_info=True)
        if not storage.exists(destino):
            return None
    return destino


def abrir_como_visto(storage, nome: str, r):
    """O arquivo COMO ELE APARECE NA TELA: cortado quando há recorte, o original
    quando não há.

    Existe para que "o que se vê" e "o que se baixa" não possam divergir. São
    três portas — a prévia, o download de um documento e o ZIP da lista de
    passageiros — e cada uma que resolvesse isso por conta própria seria uma
    chance de alguém receber a foto com a mesa em volta depois de a agência ter
    enquadrado o documento.
    """
    caminho = recorte_em_storage(storage, nome, r)
    return storage.open(caminho or nome, 'rb')
