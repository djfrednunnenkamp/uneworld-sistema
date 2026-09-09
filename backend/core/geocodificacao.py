"""ONDE FICA UM LUGAR — resolvido no SERVIDOR.

O mapa do roteiro precisa da coordenada da cidade que a pessoa escolheu. Isso
era perguntado ao Nominatim (OpenStreetMap) pelo NAVEGADOR de cada usuário, e
isso tem três problemas: o limite é por quem pergunta (uma busca por segundo,
então marcar cinco cidades seguidas falhava), a CSP do servidor precisa liberar
o endereço (não liberava, e a busca "não achava nada" só em produção) e a
resposta não ficava guardada em lugar nenhum — a mesma cidade era perguntada de
novo por cada pessoa, para sempre.

Aqui a pergunta é feita uma vez, no servidor, e a resposta vira parte do
catálogo (`ConfigCity.latitude/longitude`): o segundo roteiro que usar aquela
cidade não pergunta a ninguém.
"""
import requests

ORIGEM = 'https://nominatim.openstreetmap.org/search'
# O Nominatim recusa (403) quem não se identifica — é o combinado de uso dele.
AGENTE = 'UneWorld/1.0 (sistema de agencia de viagens)'


def coordenada_da_cidade(cidade):
    """(lat, lng) da cidade do catálogo, buscando fora só na primeira vez.

    Devolve `(None, None)` quando não dá para descobrir — quem chama decide o
    que fazer (a tela oferece marcar o ponto à mão)."""
    if cidade is None:
        return (None, None)
    if cidade.latitude is not None and cidade.longitude is not None:
        return (cidade.latitude, cidade.longitude)

    partes = [cidade.name]
    estado = getattr(cidade, 'state', None)
    if estado is not None:
        pais = getattr(estado, 'country', None)
        if pais is not None:
            partes.append(pais.name)
    achado = buscar_lugar(', '.join(p for p in partes if p))
    if not achado:
        return (None, None)

    lat, lng = achado
    # O catálogo aprende — para todo mundo, e para sempre.
    cidade.latitude, cidade.longitude = lat, lng
    cidade.save(update_fields=['latitude', 'longitude'])
    return (lat, lng)


def buscar_lugar(texto):
    """(lat, lng) do primeiro resultado, ou None. Nunca levanta: um serviço de
    fora fora do ar não pode derrubar o pedido de quem só queria pôr um ponto
    no mapa."""
    if not (texto or '').strip():
        return None
    # A suíte de testes não fala com serviço de fora: além de deixar o resultado
    # nas mãos da internet, o Nominatim limita quem o consulta em massa — e é o
    # mesmo endereço para todo mundo aqui. Quem precisa de coordenada no teste
    # troca esta função por uma de mentira (`patch`), como já fazem os testes do
    # ponto do mapa.
    from core.testing import em_teste
    if em_teste():
        return None
    try:
        r = requests.get(ORIGEM, params={'format': 'jsonv2', 'limit': 1, 'q': texto},
                         headers={'User-Agent': AGENTE, 'Accept': 'application/json'},
                         timeout=8)
        if not r.ok:
            return None
        dados = r.json()
        if not isinstance(dados, list) or not dados:
            return None
        return (float(dados[0]['lat']), float(dados[0]['lon']))
    except Exception:
        return None
