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
