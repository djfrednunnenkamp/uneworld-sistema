"""Nome de download BONITO e SEGURO para mídia da Galeria — o construtor DESTE caso.

Formato: ``Tipo - Roteiro - nº 2 - Cidade - País - Descrição - ID.ext`` (partes
ausentes são puladas; o ID vai sempre por último para evitar colisões). O nome é
calculado DINAMICAMENTE no download — editar metadados muda o próximo nome sem
mover arquivo.

O ROTEIRO E A POSIÇÃO entram porque foi o que o Fred pediu em 05/10/2026:
*"lâmina tal do roteiro tal; imagem do roteiro tal número 2, que é a posição
dela"*. Mídia do BANCO GERAL (a que não pertence a roteiro nenhum) continua só
com tipo + lugar + legenda: não há roteiro para citar, e a posição dela não quer
dizer nada fora de uma lista.

A limpeza das partes e o cabeçalho `Content-Disposition` vêm de
`core/nomesDeDownload.py` — a regra de saneamento do sistema é uma só, e é lá
que também moram os nomes de documento, currículo, contrato e arquivo do Drive.
"""
from __future__ import annotations

from core.nomesDeDownload import content_disposition, extensao, limpar, montar

# Compatibilidade: este módulo expôs `sanitize_component` desde o início e ele é
# chamado de fora (serializers e testes). É a mesma função de `limpar`.
sanitize_component = limpar

__all__ = ['type_label', 'sanitize_component', 'download_basename',
           'download_filename', 'content_disposition']


def type_label(img) -> str:
    """Rótulo amigável do tipo — reusa os choices do modelo (sem duplicar tradução)."""
    if img.subject_type:
        return dict(img.SUBJECT_CHOICES).get(img.subject_type, img.subject_type)
    if img.kind == 'blocking':
        return 'Lâmina'
    return 'Vídeo' if img.is_video else 'Imagem'


def _geo_parts(img) -> list:
    """[Cidade, País] usando o explícito OU derivando o país da cidade."""
    parts = []
    city = img.city.name if (img.city_id and img.city) else ''
    country = ''
    if img.country_id and img.country:
        country = img.country.name
    elif img.city_id and img.city and img.city.state_id and img.city.state and img.city.state.country_id:
        country = img.city.state.country.name
    if not (city or country) and img.continent_id and img.continent:
        # Só usa continente quando não há cidade nem país (acrescenta info útil).
        parts.append(img.continent.name)
    if city:
        parts.append(city)
    if country:
        parts.append(country)
    return parts


def _itinerary_parts(img) -> list:
    """[Nome do roteiro, "nº 2"] — vazio para mídia do banco geral.

    A posição é `order + 1`: `order` é o campo pelo qual a lista se ordena (a
    lâmina de `order` 0 é a primeira, a padrão do bloqueio), então somar um dá o
    número que a pessoa vê na tela. Não vale uma consulta para contar irmãos: o
    download de uma galeria inteira faria uma por arquivo.
    """
    if not getattr(img, 'itinerary_id', None):
        return []
    from core.nomesDeDownload import nome_do_roteiro
    parts = [nome_do_roteiro(getattr(img, 'itinerary', None))]
    order = getattr(img, 'order', None)
    if isinstance(order, int):
        parts.append(f'nº {order + 1}')
    return parts


def download_basename(img) -> str:
    """Nome (sem extensão): Tipo - Roteiro - nº - Cidade - País - Descrição - ID."""
    partes = [type_label(img)]
    partes += _itinerary_parts(img)
    partes += _geo_parts(img)
    if img.caption:
        partes.append(limpar(img.caption, max_len=100))
    partes.append(str(img.id))              # ID sempre por último (anti-colisão)
    return montar(partes, reserva=f'midia-{img.id}', max_parte=100)


def download_filename(img, ext: str) -> str:
    """Nome completo com extensão real (minúscula)."""
    ext = ext if str(ext).startswith('.') else '.' + str(ext)
    return f'{download_basename(img)}{extensao(ext, padrao=ext.lower())}'
