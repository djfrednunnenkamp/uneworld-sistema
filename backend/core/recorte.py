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

╔══════════════════════════════════════════════════════════════════════════╗
║  DOCUMENTO DE DOIS LADOS TEM UM RETÂNGULO POR LADO.                      ║
╚══════════════════════════════════════════════════════════════════════════╝

Um RG é um arquivo só com as duas faces empilhadas (`core/images.py::
juntar_frente_e_verso`), e as duas foram tiradas em momentos diferentes: a
frente sai com a mesa em volta e o verso não, ou o contrário. Uma moldura só,
sobre a imagem inteira, obrigava a escolher qual das duas enquadrar — a outra
ficava como estava (Fred, 25/09/2026: *"preciso de uma abinha para cortar o da
frente e o de trás"*).

Então o recorte também pode ser `{'frente': {...}, 'verso': {...}}`, e cada
retângulo é em frações **daquele lado**, não da imagem inteira: a emenda pode
mudar de lugar (girar um lado reescala o outro) e o enquadramento continua
valendo. Na hora de servir, cada face é cortada e as duas são empilhadas de
novo, com a mesma emenda branca do envio.

A forma antiga — um retângulo solto — continua valendo e é o que um documento
de um lado só usa.

E O RECORTE DE UM LADO TEM DUAS FORMAS: a MOLDURA (`{x, y, w, h}`, o retângulo
de sempre) e os CANTOS (`{'cantos': [[x,y] × 4]}`), que endireitam a foto torta
— ver `core/perspectiva.py`. As duas são frações da imagem e as duas são
metadado: o arquivo continua inteiro no disco em qualquer uma delas.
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


#: Os dois lados de um documento empilhado, na ordem em que aparecem.
LADOS = ('frente', 'verso')


def _normalizar_cantos(dado) -> dict:
    """Os quatro pontos limpos, ou `{}` — a mesma desconfiança do retângulo.

    Ponto fora da imagem é ACEITO depois de aparado para a borda: quem marca o
    canto de um documento que sai da foto arrasta para fora de propósito, e
    recusar o recorte inteiro por isso seria perder o trabalho da pessoa.
    """
    pontos = dado.get('cantos') if isinstance(dado, dict) else None
    if not isinstance(pontos, (list, tuple)) or len(pontos) != 4:
        return {}
    limpos = []
    for p in pontos:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            return {}
        try:
            x, y = float(p[0]), float(p[1])
        except (TypeError, ValueError):
            return {}
        if x != x or y != y:      # NaN
            return {}
        limpos.append([round(_limitar(x), CASAS), round(_limitar(y), CASAS)])
    from core.perspectiva import e_inteiro as cantos_inteiros
    return {} if cantos_inteiros(limpos) else {'cantos': limpos}


def normalizar(dado) -> dict:
    """O recorte limpo — um retângulo, ou um por lado — ou `{}` quando não há.

    A forma por lado é reconhecida pelas chaves; cada retângulo passa pela
    mesma limpeza da forma antiga, e lado que ficou inteiro simplesmente sai
    (guardar "a imagem toda" é guardar nada).
    """
    if isinstance(dado, dict) and 'cantos' in dado:
        return _normalizar_cantos(dado)
    if isinstance(dado, dict) and any(lado in dado for lado in LADOS):
        saida = {}
        for lado in LADOS:
            bruto = dado.get(lado)
            r = (_normalizar_cantos(bruto) if isinstance(bruto, dict) and 'cantos' in bruto
                 else _normalizar_retangulo(bruto))
            if r:
                saida[lado] = r
        return saida
    return _normalizar_retangulo(dado)


def por_lado(r):
    """`{'frente': ret, 'verso': ret}` quando o recorte é por lado; senão None."""
    if isinstance(r, dict) and any(lado in r for lado in LADOS):
        return {lado: r[lado] for lado in LADOS if r.get(lado)}
    return None


def _normalizar_retangulo(dado) -> dict:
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
    lados = por_lado(r)
    if lados is not None:
        return all(e_inteiro(lados.get(lado)) for lado in LADOS)
    if 'cantos' in r:
        from core.perspectiva import e_inteiro as cantos_inteiros
        return cantos_inteiros(r.get('cantos'))
    return (r.get('x', 0) <= 0.001 and r.get('y', 0) <= 0.001
            and r.get('w', 1) >= 0.999 and r.get('h', 1) >= 0.999)


def selo_da_previa(nome_do_arquivo: str, r) -> str:
    """A marca que vai na URL da prévia — do ARQUIVO e do enquadramento.

    O endereço da prévia é FIXO (`/api/.../preview/`), e a resposta fica uma
    hora no navegador. Então tudo o que pode mudar a imagem precisa mudar o
    endereço, senão a tela mostra o que já foi trocado.

    Duas coisas mudam a imagem:
      · o ENQUADRAMENTO (o retângulo guardado) — era o único que contava aqui;
      · o ARQUIVO, que troca de nome quando alguém GIRA o documento. Girar
        grava um arquivo novo justamente para não deixar cache servindo a
        versão torta — e a marca não olhava para ele. Um documento sem corte,
        girado, mantinha o mesmo endereço: a foto deitada ficava na tela até o
        prazo vencer.

    Por isso a marca sai dos DOIS. Ela é curta porque só precisa MUDAR quando
    algo muda — não precisa dizer o que é.
    """
    assinatura = f'{nome_do_arquivo or ""}|{marca(r)}'
    return hashlib.sha256(assinatura.encode('utf-8')).hexdigest()[:12]


def marca(r) -> str:
    """Uma marca curta e estável do retângulo, para entrar na URL da prévia.

    Sem ela, cortar a foto não mudaria o endereço: o navegador (e a miniatura
    guardada com `max-age`) continuaria mostrando o enquadramento velho por uma
    hora, e quem acabou de cortar juraria que o botão não funcionou.
    """
    if e_inteiro(r):
        return ''
    def _so_o_que_conta(um):
        return {'cantos': um['cantos']} if 'cantos' in um else {k: um[k] for k in ('x', 'y', 'w', 'h')}
    lados = por_lado(r)
    alvo = ({lado: _so_o_que_conta(ret) for lado, ret in lados.items()} if lados is not None
            else _so_o_que_conta(r))
    texto = json.dumps(alvo, sort_keys=True)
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
    # GIRAR A IMAGEM INTEIRA desfaz um recorte POR LADO: a rotação embaralha o
    # empilhamento (as faces deixam de estar uma sobre a outra), e não há
    # retângulo equivalente do outro lado dessa conta. Melhor a foto inteira
    # que um corte apontando para o lugar errado.
    if por_lado(r) is not None or 'cantos' in r:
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


#: A emenda entre as duas faces — a mesma do envio (`core/images.py`).
EMENDA = 6


def _cortar_pil(img, r):
    """O que a moldura ou os cantos daquele lado fazem com a imagem."""
    if isinstance(r, dict) and 'cantos' in r:
        from core.perspectiva import endireitar
        return endireitar(img, r['cantos'])
    r = _normalizar_retangulo(r)
    return img.crop(em_pixels(r, img.width, img.height)) if r else img


def _empilhar(de_cima, de_baixo):
    """As duas faces uma sobre a outra, como no envio: a de baixo reescalada
    para a largura da de cima e uma faixa branca no meio (sem ela, dois
    documentos claros viram um borrão só). Devolve `(imagem, y_da_emenda)`."""
    from PIL import Image as _Image
    largura = de_cima.width
    if de_baixo.width != largura:
        altura = max(1, round(de_baixo.height * largura / de_baixo.width))
        de_baixo = de_baixo.resize((largura, altura), _Image.LANCZOS)
    total = de_cima.height + EMENDA + de_baixo.height
    juntas = _Image.new('RGB', (largura, total), (255, 255, 255))
    juntas.paste(de_cima, (0, 0))
    juntas.paste(de_baixo, (0, de_cima.height + EMENDA))
    return juntas, de_cima.height + EMENDA // 2


def _recortar_dois_lados(img, lados, divisao):
    """Cada face cortada pela moldura dela, e as duas empilhadas de novo.

    Sem saber ONDE termina a frente não há como separar as faces — e cortar no
    lugar errado é pior que não cortar. Nesse caso (documento antigo, sem a
    marca) devolve None e quem chamou serve a imagem como está.
    """
    if not divisao or not (0 < int(divisao) < img.height):
        return None
    divisao = int(divisao)
    cima = _cortar_pil(img.crop((0, 0, img.width, divisao)), lados.get('frente'))
    baixo = _cortar_pil(img.crop((0, divisao, img.width, img.height)), lados.get('verso'))
    juntas, _ = _empilhar(cima, baixo)
    return juntas


def recortar_bytes(bruto: bytes, r, divisao=None) -> bytes:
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
    lados = por_lado(r)
    if lados is not None:
        cortada = _recortar_dois_lados(img, lados, divisao)
        if cortada is None:
            return bruto
        img = cortada
    else:
        img = _cortar_pil(img, r)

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


def recorte_em_storage(storage, origem: str, r, divisao=None) -> str | None:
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
        cortado = recortar_bytes(bruto, r, divisao=divisao)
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


def abrir_como_visto(storage, nome: str, r, divisao=None):
    """O arquivo COMO ELE APARECE NA TELA: cortado quando há recorte, o original
    quando não há.

    Existe para que "o que se vê" e "o que se baixa" não possam divergir. São
    três portas — a prévia, o download de um documento e o ZIP da lista de
    passageiros — e cada uma que resolvesse isso por conta própria seria uma
    chance de alguém receber a foto com a mesa em volta depois de a agência ter
    enquadrado o documento.
    """
    caminho = recorte_em_storage(storage, nome, r, divisao=divisao)
    return storage.open(caminho or nome, 'rb')
