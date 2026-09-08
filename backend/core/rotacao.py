"""GIRAR E ESPELHAR UM DOCUMENTO — o conserto para a foto que veio deitada.

Documento fotografado com o celular chega de qualquer jeito: de lado, de cabeça
para baixo, ou espelhado (a câmera frontal inverte, e muita gente tira a foto
por ela). Isso não é motivo para pedir a foto de novo a um cliente que já mandou
a dele — nem para a agência conviver com um passaporte que só se lê torcendo o
pescoço.

Aqui a correção é aplicada NO ARQUIVO, não na tela: quem abrir o documento
depois — o PDF do contrato, o voucher, a conferência — vê a versão certa, e não
depende de um ângulo guardado à parte que alguém esqueceria de aplicar.

Imagem e PDF se comportam diferente e é de propósito:
  · IMAGEM gira e espelha (o espelho conserta a foto da câmera frontal);
  · PDF só GIRA. Espelhar um PDF significaria rasterizar a página — trocar o
    texto por uma foto do texto, perdendo a seleção e a qualidade. Quem tem um
    PDF espelhado tem um problema anterior, na digitalização.
"""
import io

from PIL import Image, ImageOps

GIROS = (90, 180, 270)
ESPELHOS = ('horizontal', 'vertical')


class RotacaoInvalida(Exception):
    """O que foi pedido não dá para fazer neste arquivo — a mensagem é para a tela."""


def _e_pdf(raw: bytes) -> bool:
    return raw[:5] == b'%PDF-'


def achar_divisao(raw: bytes):
    """Onde termina a frente, numa imagem com os dois lados empilhados.

    Vale para o que foi guardado ANTES de a marca existir: a emenda é uma faixa
    branca que atravessa a imagem inteira, deixada de propósito ao empilhar as
    duas faces. Procura essa faixa no meio da imagem (entre 25% e 75% da
    altura); não achando, devolve None — e quem chamou diz que não dá para
    girar um lado só, em vez de cortar no lugar errado.
    """
    try:
        img = Image.open(io.BytesIO(raw)).convert('L')
        img.load()
    except Exception:
        return None
    largura, altura = img.size
    if altura < 40:
        return None
    pixels = img.load()
    passo = max(1, largura // 40)          # amostra de colunas: a faixa é inteira
    faixas, atual = [], None
    for y in range(int(altura * 0.25), int(altura * 0.75)):
        clara = all(pixels[x, y] >= 245 for x in range(0, largura, passo))
        if clara:
            atual = (atual[0], y) if atual else (y, y)
        elif atual:
            faixas.append(atual); atual = None
    if atual:
        faixas.append(atual)
    if not faixas:
        return None
    # A maior faixa contínua é a emenda (linhas claras soltas acontecem em
    # documento de fundo claro; a emenda é a mais grossa).
    ini, fim = max(faixas, key=lambda f: f[1] - f[0])
    return (ini + fim) // 2


def girar_pedaco(raw: bytes, *, divisao: int, lado: str, graus: int = 0, espelho: str = '') -> tuple:
    """Endireita UM LADO de um documento com as duas faces empilhadas.

    Devolve `(bytes, nova_divisao)`. A foto da frente sai deitada e a de trás
    não — girar a imagem inteira consertaria uma e quebraria a outra, que é
    exatamente o que acontecia antes.

    O lado corrigido é reescalado para a largura do outro (girar 90° muda a
    proporção) e a emenda branca é redesenhada, para a imagem continuar sendo o
    documento de sempre: um arquivo, dois lados, na ordem certa.
    """
    if lado not in ('frente', 'verso'):
        raise RotacaoInvalida('O lado é "frente" ou "verso".')
    if _e_pdf(raw):
        raise RotacaoInvalida('PDF não tem lados empilhados — gire o documento inteiro.')
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = ImageOps.exif_transpose(img)
    except Exception:
        raise RotacaoInvalida('Não foi possível abrir este arquivo como imagem.')
    if not divisao or not (0 < divisao < img.height):
        raise RotacaoInvalida('Não dá para saber onde termina a frente neste documento — gire a imagem inteira.')

    SEPARADOR = 6
    de_cima = img.crop((0, 0, img.width, divisao))
    de_baixo = img.crop((0, min(divisao + SEPARADOR, img.height), img.width, img.height))
    alvo, outro = (de_cima, de_baixo) if lado == 'frente' else (de_baixo, de_cima)

    if espelho == 'horizontal':
        alvo = ImageOps.mirror(alvo)
    elif espelho == 'vertical':
        alvo = ImageOps.flip(alvo)
    elif espelho:
        raise RotacaoInvalida('O espelho é "horizontal" ou "vertical".')
    graus = int(graus or 0) % 360
    if graus and graus not in GIROS:
        raise RotacaoInvalida('Só dá para girar em 90, 180 ou 270 graus.')
    if graus:
        alvo = alvo.rotate(-graus, expand=True)

    largura = outro.width
    if alvo.width != largura:
        nova_altura = max(1, round(alvo.height * largura / alvo.width))
        alvo = alvo.resize((largura, nova_altura), Image.LANCZOS)

    nova_cima, nova_baixo = (alvo, outro) if lado == 'frente' else (outro, alvo)
    juntas = Image.new('RGB', (largura, nova_cima.height + SEPARADOR + nova_baixo.height), (255, 255, 255))
    juntas.paste(nova_cima.convert('RGB'), (0, 0))
    juntas.paste(nova_baixo.convert('RGB'), (0, nova_cima.height + SEPARADOR))
    saida = io.BytesIO()
    juntas.save(saida, format='WEBP', quality=90, method=4)
    return saida.getvalue(), nova_cima.height


def girar_arquivo(raw: bytes, *, graus: int = 0, espelho: str = '') -> bytes:
    """O arquivo já girado/espelhado, pronto para substituir o original.

    `graus` é o giro HORÁRIO (90, 180, 270) e `espelho` é 'horizontal' ou
    'vertical'. Os dois podem vir juntos: primeiro espelha, depois gira — a
    mesma ordem que a tela mostra na prévia, senão o resultado gravado não é o
    que a pessoa viu antes de salvar.
    """
    graus = int(graus or 0) % 360
    if graus and graus not in GIROS:
        raise RotacaoInvalida('Só dá para girar em 90, 180 ou 270 graus.')
    if espelho and espelho not in ESPELHOS:
        raise RotacaoInvalida('O espelho é "horizontal" ou "vertical".')
    if not graus and not espelho:
        return raw

    if _e_pdf(raw):
        if espelho:
            raise RotacaoInvalida('PDF só pode ser girado — para espelhar, envie a imagem.')
        return _girar_pdf(raw, graus)
    return _girar_imagem(raw, graus, espelho)


def _girar_imagem(raw: bytes, graus: int, espelho: str) -> bytes:
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise RotacaoInvalida('Não foi possível abrir este arquivo como imagem.')
    formato = (img.format or 'JPEG').upper()
    # A orientação do EXIF entra ANTES: senão a foto que o celular já mostrava
    # em pé giraria a partir do lado errado, e o resultado sairia ao contrário
    # do que a pessoa viu na tela.
    img = ImageOps.exif_transpose(img)
    if espelho == 'horizontal':
        img = ImageOps.mirror(img)
    elif espelho == 'vertical':
        img = ImageOps.flip(img)
    if graus:
        # `rotate` do PIL é ANTI-horário; a tela fala em horário.
        img = img.rotate(-graus, expand=True)

    saida = io.BytesIO()
    if formato in ('JPG', 'JPEG', 'MPO'):
        # JPEG não guarda transparência; imagem com canal alfa vira RGB.
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        img.save(saida, format='JPEG', quality=92, optimize=True)
    elif formato == 'WEBP':
        img.save(saida, format='WEBP', quality=92, method=4)
    elif formato == 'PNG':
        img.save(saida, format='PNG', optimize=True)
    else:
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        img.save(saida, format='JPEG', quality=92, optimize=True)
    return saida.getvalue()


def _girar_pdf(raw: bytes, graus: int) -> bytes:
    import fitz
    try:
        doc = fitz.open(stream=raw, filetype='pdf')
    except Exception:
        raise RotacaoInvalida('Não foi possível abrir este PDF.')
    try:
        for pagina in doc:
            # `set_rotation` é acumulativo em relação ao que a página já tem —
            # girar uma página que já vinha girada tem de somar, não substituir.
            pagina.set_rotation((pagina.rotation + graus) % 360)
        return doc.tobytes()
    finally:
        doc.close()
