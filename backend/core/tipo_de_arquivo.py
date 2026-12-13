"""O TIPO REAL DE UM ARQUIVO, lido dos bytes.

Nenhuma view confia no nome nem no `Content-Type` que o navegador mandou: um
".jpg" com bytes de HTML servido inline executaria na origem da API. A regra é
sempre a mesma — olhar a assinatura do conteúdo e só servir inline o que está
nesta lista curta.

WEBP ENTROU EM 23/09/2026, e faltava: o pipeline de imagem converte TODO upload
para WebP (`core/images.py`), então a prévia de um documento enviado hoje caía
no "tipo desconhecido" e era devolvida como download — a foto do RG não abria
na tela, e quem conferia documento precisava baixar cada um. Servir WebP inline
é tão seguro quanto PNG: é imagem estática, não executa nada.
"""

#: Assinatura → Content-Type. `RIFF` é o contêiner (WebP, WAV, AVI); o que diz
#: que é imagem são os bytes 8..12, por isso ele não entra por prefixo simples.
ASSINATURAS = {
    b'\xff\xd8\xff':       'image/jpeg',
    b'\x89PNG\r\n\x1a\n': 'image/png',
    b'GIF87a':              'image/gif',
    b'GIF89a':              'image/gif',
    b'%PDF':                'application/pdf',
}


def tipo_seguro(cabecalho: bytes) -> str | None:
    """O Content-Type seguro para servir inline, ou None (nunca renderizar)."""
    if not cabecalho:
        return None
    for assinatura, ctype in ASSINATURAS.items():
        if cabecalho.startswith(assinatura):
            return ctype
    if cabecalho[:4] == b'RIFF' and cabecalho[8:12] == b'WEBP':
        return 'image/webp'
    return None


def tipo_seguro_de_arquivo(caminho) -> str | None:
    """O mesmo, lendo os primeiros bytes do arquivo no disco."""
    try:
        with open(caminho, 'rb') as fh:
            return tipo_seguro(fh.read(16))
    except OSError:
        return None
