"""O NOME DO ARQUIVO BAIXADO É DESCRITIVO — E NÃO VEM DO BANCO.

Pedido do Fred (05/10/2026): *"eu não quero que nenhum nome de imagem que eu
vou fazer upload seja salvo no banco de dados — é uma informação inútil. E
quando eu for fazer download de qualquer coisa — documento, lâmina, foto — o
nome tem que ser descritivo: documento tal da pessoa tal com validade tal,
lâmina tal do roteiro tal, imagem do roteiro tal número 2."*

São duas metades da mesma regra, e esta é a casa das duas:

1. **NADA DO NOME ENVIADO É GRAVADO.** `IMG_20260114_093512.jpg`,
   `WhatsApp Image 2026-01-14 at 09.35.12.jpeg`, `digitalizar0001.pdf` — nenhum
   deles diz o que o arquivo é, e todos ocupavam uma coluna de 255 caracteres em
   cinco tabelas. No disco o nome nunca foi o do cliente (todo `upload_to` do
   sistema sorteia um uuid, por segurança); o que existia era uma CÓPIA do nome
   guardada ao lado, só para devolvê-la no download. As colunas foram removidas
   (`passengers.PassengerDocument.original_name`,
   `passengers.DocumentUploadStaging.original_name`, `itineraries.ItineraryImage.orig_name`,
   `curriculos.Curriculo.arquivo_nome`, `drive.DriveNode.original_name`).

2. **O NOME É MONTADO NA HORA DO DOWNLOAD, a partir dos dados.** É melhor por
   três motivos, e o primeiro é o que o Fred pediu: o arquivo que desce para a
   pasta de Downloads se explica sozinho. O segundo é que ele ACOMPANHA o
   cadastro — corrigir o nome do passageiro ou a legenda da foto muda o próximo
   download, sem mover arquivo nenhum. O terceiro é segurança: nome vindo de
   fora nunca encosta num caminho de disco nem num cabeçalho HTTP.

EXCEÇÃO ÚNICA, e consciente: **Meus Documentos** (`drive.DriveNode.name`) e o
painel de documentos do roteiro (`itineraries.ItineraryDocument.name`). Ali o
nome não é metadado escondido — é o TÍTULO que a pessoa vê na lista, renomeia e
procura. Guardar "Contrato Hotel Ibis.docx" num gerenciador de arquivos é o
serviço, não sujeira; o que esses dois perderam foi a cópia duplicada do nome
original (que ficava velha quando alguém renomeava) e o download pelo uuid.

FORMATO ÚNICO: ``Parte - Parte - Parte.ext``. Partes vazias são puladas, a
extensão sai sempre em minúsculas e sai do ARQUIVO (nunca do que o cliente
disse que o arquivo era). Acentos ficam: o `Content-Disposition` leva
`filename*` em UTF-8 (RFC 6266/5987) com um `filename` ASCII de reserva.

Quem baixa mídia da Galeria usa `itineraries/gallery_naming.py` — ele é o
construtor daquele caso (tipo + lugar + legenda + roteiro + posição) e importa
daqui o saneamento e o cabeçalho, para não haver duas regras de limpeza.
"""
from __future__ import annotations

import os
import re
import unicodedata
from urllib.parse import quote

# Proibidos num NOME DE ARQUIVO: separadores de path do Windows/Unix, os
# caracteres que o Windows recusa, controle (inclui CR/LF → anti-CRLF injection
# no cabeçalho) e DEL.
_PROIBIDOS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')

# Extensões conhecidas (nunca confiamos na extensão que o cliente mandou, mas a
# do arquivo no storage é nossa — foi escrita pelo `upload_to`).
_EXT_OK = re.compile(r'^\.[A-Za-z0-9]{1,8}$')


def limpar(parte, max_len=80) -> str:
    """Limpa UMA parte do nome (não um caminho): tira proibidos e controle,
    desarma `..`, junta espaços e apara `.`/espaço das pontas. Mantém acentos."""
    if parte is None or parte == '':
        return ''
    s = unicodedata.normalize('NFC', str(parte))
    s = _PROIBIDOS.sub(' ', s)
    s = s.replace('..', ' ')
    s = re.sub(r'\s+', ' ', s).strip(' .')
    return s[:max_len].strip(' .')


def extensao(*candidatos, padrao='') -> str:
    """A extensão (minúscula, com ponto) do primeiro candidato que tiver uma.

    Candidato pode ser texto ou um `FieldFile` — é o jeito de dizer "pega do
    arquivo no storage, e se ele não tiver, do nome que eu já montei". Devolve
    `padrao` quando nenhum serve; extensão estranha (longa, com espaço, com
    caractere fora de letra/número) é descartada em vez de entrar no nome."""
    for c in candidatos:
        nome = str(getattr(c, 'name', c) or '')
        # Candidato que JÁ é uma extensão (".jpg"): `os.path.splitext` não ajuda
        # aqui — ele lê ".jpg" como nome de arquivo oculto, sem extensão nenhuma.
        # Sem ponto é NOME DE ARQUIVO sem extensão ("digitalizar0001"), não uma
        # extensão: devolver ".digitalizar0001" seria pior do que não devolver nada.
        ext = nome.lower() if nome.startswith('.') else os.path.splitext(nome)[1].lower()
        if _EXT_OK.match(ext):
            return ext
    return padrao.lower() if padrao else ''


def montar(partes, ext='', *, reserva='arquivo', max_len=200, max_parte=80) -> str:
    """Junta as partes com ` - `, pula as vazias e põe a extensão.

    `max_len` corta o nome inteiro: sistema de arquivos tem limite (255 bytes no
    ext4/NTFS) e uma legenda comprida com três partes antes dela passa fácil.
    `max_parte` é o teto de CADA parte — uma legenda de 500 caracteres não pode
    empurrar o nome da pessoa (ou o id) para fora do nome."""
    limpas = [p for p in (limpar(x, max_parte) for x in (partes or [])) if p]
    base = ' - '.join(limpas)
    base = re.sub(r'(?:\s*-\s*){2,}', ' - ', base).strip(' .-')
    if not base:
        base = reserva
    ext = extensao(ext, padrao='')
    return f'{base[:max_len].strip(" .-")}{ext}'


def content_disposition(nome, *, inline=False) -> str:
    """Cabeçalho `Content-Disposition` com reserva ASCII (`filename`) + UTF-8
    (`filename*`), conforme RFC 6266/5987 — clientes antigos leem o primeiro,
    os de hoje o segundo (e é o segundo que preserva "Lâmina"/"Currículo").

    `quote` percent-encoda o que não é seguro, o que também fecha a porta para
    aspas e CRLF no cabeçalho."""
    nome = limpar(nome, max_len=255) or 'arquivo'
    ascii_nome = unicodedata.normalize('NFKD', nome).encode('ascii', 'ignore').decode('ascii')
    ascii_nome = ascii_nome.replace('"', '').replace('\\', '').strip() or 'download'
    tipo = 'inline' if inline else 'attachment'
    return "%s; filename=\"%s\"; filename*=UTF-8''%s" % (tipo, ascii_nome, quote(nome))


def _data(d, prefixo='') -> str:
    """Data no formato que se lê em nome de arquivo (dd-mm-aaaa), com rótulo."""
    if not d:
        return ''
    try:
        texto = d.strftime('%d-%m-%Y')
    except Exception:                                        # noqa: BLE001
        texto = str(d)
    return f'{prefixo} {texto}'.strip()


# ── Passageiro ──────────────────────────────────────────────────────────────
def rotulo_do_tipo_de_documento(doc_type) -> str:
    """Rótulo legível do tipo de documento. O tipo é CONFIGURÁVEL
    (Configurações › Tipos de documento), então o cadastro manda; os tipos que
    vêm de fábrica têm os choices do modelo como reserva."""
    from passengers.models import PassengerDocument
    chave = (doc_type or '').strip()
    try:
        from config_api.models import CustomDocType
        label = (CustomDocType.objects.filter(key=chave)
                 .values_list('label', flat=True).first())
        if label:
            return label
    except Exception:                                        # noqa: BLE001
        pass
    return dict(PassengerDocument.DOC_TYPE_CHOICES).get(chave, chave or 'Documento')


def nome_de_documento_de_passageiro(doc, *, rotulo=None) -> str:
    """`Passaporte - MARIA SOUZA - validade 12-05-2030.pdf`.

    A VALIDADE entra no nome porque é o que distingue dois arquivos do mesmo
    tipo da mesma pessoa (o passaporte que venceu e o novo), e é a pergunta que
    se faz do documento depois de baixá-lo. Sem validade, vale a emissão; sem
    nenhuma das duas, o nome fica com tipo + pessoa, que já basta."""
    rot = limpar(rotulo or '') or rotulo_do_tipo_de_documento(getattr(doc, 'doc_type', ''))
    # O nome personalizado ("Passaporte Brasil", "Visto Americano") é o que
    # distingue dois documentos do mesmo tipo — entra quando acrescenta algo.
    etiqueta = limpar(getattr(doc, 'label', '') or '')
    if etiqueta and _sem_acento(etiqueta).lower().startswith(_sem_acento(rot).lower()):
        rot, etiqueta = etiqueta, ''
    pessoa = ''
    p = getattr(doc, 'passenger', None)
    if p is not None:
        pessoa = (getattr(p, 'full_name', '') or '').strip() or f'passageiro {getattr(p, "id", "")}'.strip()
    quando = (_data(getattr(doc, 'expiry_date', None), 'validade')
              or _data(getattr(doc, 'issued_date', None), 'emitido'))
    return montar([rot, etiqueta, pessoa, quando],
                  extensao(getattr(doc, 'file', None), padrao=''),
                  reserva=f'documento {getattr(doc, "id", "") or ""}'.strip())


def nome_de_foto_de_passageiro(passageiro) -> str:
    """`Foto - MARIA SOUZA.webp`."""
    return montar(['Foto', (getattr(passageiro, 'full_name', '') or '').strip()],
                  extensao(getattr(passageiro, 'photo', None), padrao='.webp'),
                  reserva='foto')


# ── Roteiro ─────────────────────────────────────────────────────────────────
def nome_do_roteiro(itinerary) -> str:
    """O roteiro como ele entra em nome de arquivo (nome, ou `Roteiro 123`)."""
    if itinerary is None:
        return ''
    return (limpar(getattr(itinerary, 'name', '') or '', max_len=70)
            or f'Roteiro {getattr(itinerary, "id", "") or ""}'.strip())


def nome_de_documento_do_roteiro(doc) -> str:
    """`Documento - PARIS EM 7 DIAS - Contrato do hotel.docx`.

    O título do documento é da pessoa que o anexou (e ela renomeia quando
    quiser); o que o download acrescenta é DE QUEM ele é — baixar três
    "Contrato.docx" de três roteiros diferentes era o caso em que o nome do
    arquivo não ajudava ninguém."""
    titulo = limpar(getattr(doc, 'name', '') or '', max_len=120)
    ext = extensao(getattr(doc, 'file', None), titulo, padrao='')
    if ext and titulo.lower().endswith(ext):
        titulo = titulo[: -len(ext)].strip(' .')
    return montar(['Documento', nome_do_roteiro(getattr(doc, 'itinerary', None)), titulo],
                  ext, reserva=f'documento {getattr(doc, "id", "") or ""}'.strip())


def nome_de_exportacao_de_video(exp) -> str:
    """`Vídeo do roteiro - PARIS EM 7 DIAS - 12.mp4` (exportação da aba Vídeo)."""
    return montar(['Vídeo do roteiro', nome_do_roteiro(getattr(exp, 'itinerary', None)),
                   str(getattr(exp, 'id', '') or '')],
                  extensao(getattr(exp, 'file', None), padrao='.mp4'),
                  reserva='video-do-roteiro')


# ── Meus Documentos (Drive) ─────────────────────────────────────────────────
def nome_de_arquivo_do_drive(node) -> str:
    """O título que a pessoa vê na lista, com a extensão do arquivo garantida.

    Aqui NÃO entra prefixo descritivo: em Meus Documentos quem nomeia é o dono
    do arquivo, e "Documento - Contrato Ibis.docx" seria o sistema falando por
    cima dele. O que mudou é que o download deixou de cair na cópia velha do
    nome original (`original_name`, removido) — renomear vale na hora."""
    titulo = limpar(getattr(node, 'name', '') or '', max_len=180)
    ext = extensao(getattr(node, 'file', None), titulo, padrao='')
    if ext and titulo.lower().endswith(ext):
        titulo = titulo[: -len(ext)].strip(' .')
    return montar([titulo], ext, reserva=f'arquivo {getattr(node, "id", "") or ""}'.strip())


# ── Currículos ──────────────────────────────────────────────────────────────
def nome_de_curriculo(c) -> str:
    """`Currículo - Rodrigo Alves - Financeiro.pdf`.

    O nome que o candidato deu ao arquivo ("cv final 2 (1).pdf") não dizia quem
    ele era — e era justamente esse que descia para quem contrata."""
    areas = [a.strip() for a in (getattr(c, 'areas', '') or '').split(',') if a.strip()]
    rotulos = []
    try:
        mapa = dict(type(c).AREAS)
        rotulos = [mapa.get(a, a) for a in areas]
    except Exception:                                        # noqa: BLE001
        rotulos = areas
    return montar(['Currículo', (getattr(c, 'nome', '') or '').strip(), ' e '.join(rotulos[:2])],
                  extensao(getattr(c, 'arquivo', None), padrao='.pdf'),
                  reserva=f'curriculo {getattr(c, "id", "") or ""}'.strip())


# ── Contratos ───────────────────────────────────────────────────────────────
def nome_de_arquivo_de_contrato(contract, campo='signed_file') -> str:
    """`Contrato assinado - Reserva 4821 - MARIA SOUZA.pdf` (ou Comprovante)."""
    rot = 'Contrato assinado' if campo == 'signed_file' else 'Comprovante de pagamento'
    num = (getattr(contract, 'reservation_number', '') or '').strip() or str(getattr(contract, 'id', '') or '')
    quem = str(getattr(contract, 'contratante', '') or '').strip()
    return montar([rot, f'Reserva {num}' if num else '', quem],
                  extensao(getattr(contract, campo, None), padrao='.pdf'),
                  reserva='contrato')


# ── Catálogo (hotel, navio/trem, ônibus) e marca ────────────────────────────
def nome_de_midia_de_catalogo(dono, kind='image', posicao=None, ext='') -> str:
    """`Hotel Ibis Copacabana - imagem 2.jpg` — a foto do catálogo baixava com o
    uuid do disco, porque o nome saía da URL do arquivo."""
    rot = 'vídeo' if kind == 'video' else 'imagem'
    if posicao is not None:
        rot = f'{rot} {posicao}'
    return montar([limpar(dono, max_len=120), rot], extensao(ext, padrao=''), reserva='midia')


def nome_de_logo(dono, rotulo='Logo', ext='.webp') -> str:
    """`Logo - UneWorld Viagens.webp` / `Logo da sidebar - UneWorld.webp`."""
    return montar([rotulo, limpar(dono, max_len=120)], extensao(ext, padrao='.webp'), reserva='logo')


def nome_de_avatar(user, ext='.webp') -> str:
    """`Foto de perfil - Fred Nunnenkamp.webp`."""
    nome = ''
    if user is not None:
        nome = (getattr(user, 'get_full_name', lambda: '')() or getattr(user, 'username', '') or '').strip()
    return montar(['Foto de perfil', nome], extensao(ext, padrao='.webp'), reserva='foto-de-perfil')


# ── O nome que o LOG DE AUDITORIA mostra ────────────────────────────────────
# O histórico guarda uma referência estruturada do arquivo (`changes['_file']`,
# ver audit/files.py) e o campo `name` dela era o nome original do cliente.
# Agora é o mesmo nome descritivo do download: o que o log diz é o que desce
# quando alguém usa o botão Baixar daquele log.
_POR_MODELO = {
    'PassengerDocument':  nome_de_documento_de_passageiro,
    'ItineraryDocument':  nome_de_documento_do_roteiro,
    'VideoExport':        nome_de_exportacao_de_video,
    'DriveNode':          nome_de_arquivo_do_drive,
    'Curriculo':          nome_de_curriculo,
}


def nome_para_o_log(instance) -> str:
    """Nome descritivo do arquivo de um registro, para o log — '' quando o
    modelo não tem construtor próprio (aí o log cai no nome do storage, como
    sempre fez)."""
    construtor = _POR_MODELO.get(type(instance).__name__)
    if construtor is None:
        # Mídia da Galeria tem construtor próprio (tipo + lugar + roteiro + posição).
        if type(instance).__name__ == 'ItineraryImage':
            try:
                from itineraries.gallery_naming import download_filename
                return download_filename(instance, extensao(getattr(instance, 'image', None), padrao='.jpg'))
            except Exception:                                # noqa: BLE001
                return ''
        if type(instance).__name__ == 'DriveNodeVersion':
            return nome_de_arquivo_do_drive(getattr(instance, 'node', None)) if getattr(instance, 'node', None) else ''
        return ''
    try:
        return construtor(instance)
    except Exception:                                        # noqa: BLE001
        # Nome de arquivo nunca pode derrubar um log: sem ele o histórico mostra
        # a chave do storage, que é feio mas verdadeiro.
        return ''


def _sem_acento(s) -> str:
    return unicodedata.normalize('NFKD', str(s or '')).encode('ascii', 'ignore').decode('ascii')
