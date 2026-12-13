"""Em que ponto está a publicação do site — para a barra de progresso da intranet.

Quem responde é o próprio GitHub Actions (o build do `uneworld-lp`): o último
run do workflow, com a ETAPA real em que ele está. O percentual combina as duas
coisas que dá para medir sem inventar:

  · a etapa — "gerando as páginas" é quase todo o tempo; "enviando" e
    "atualizando o cache" já são o fim;
  · o tempo decorrido contra a duração típica dos últimos builds que deram
    certo (a mediana, para um build lento não distorcer a estimativa).

A resposta fica 5s em cache: a barra consulta a cada poucos segundos, e várias
pessoas com a tela aberta não podem gastar o limite de chamadas do token.
"""
import logging
import statistics
from datetime import datetime, timezone as tz

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

CHAVE_CACHE = 'sitecontent:andamento-da-publicacao'
DURACAO_PADRAO_S = 240  # sem histórico: o build típico de hoje (~4 min)

# Nome da etapa no workflow → o que a pessoa lê, e a faixa do percentual dela.
ETAPAS = [
    ('Building Application', 'Gerando as páginas do site', 12, 88),
    ('Configure AWS credentials', 'Enviando o site para o ar', 88, 90),
    ('Sync files to S3', 'Enviando o site para o ar', 90, 96),
    ('Invalidate CloudFront cache', 'Atualizando o site para os visitantes', 96, 99),
    ('Publish summary', 'Finalizando', 99, 99),
]


class AndamentoIndisponivel(Exception):
    """Sem `GITHUB_TOKEN`/`GITHUB_LP_REPO` — a barra simplesmente não aparece."""


def _get(caminho):
    token = getattr(settings, 'GITHUB_TOKEN', '')
    repo = getattr(settings, 'GITHUB_LP_REPO', '')
    if not token or not repo:
        raise AndamentoIndisponivel()
    r = requests.get(f'https://api.github.com/repos/{repo}/{caminho}',
                     headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'},
                     timeout=10)
    r.raise_for_status()
    return r.json()


def _data(texto):
    return datetime.fromisoformat(texto.replace('Z', '+00:00')) if texto else None


def _duracao_tipica(runs):
    duracoes = []
    for r in runs:
        if r.get('status') == 'completed' and r.get('conclusion') == 'success':
            ini, fim = _data(r.get('run_started_at')), _data(r.get('updated_at'))
            if ini and fim and fim > ini:
                duracoes.append((fim - ini).total_seconds())
    return int(statistics.median(duracoes[:7])) if duracoes else DURACAO_PADRAO_S


def _etapa_atual(run_id):
    """(rótulo, faixa mín, faixa máx) da etapa em andamento."""
    jobs = _get(f'actions/runs/{run_id}/jobs').get('jobs') or []
    passos = (jobs[0].get('steps') or []) if jobs else []
    atual = next((p for p in passos if p.get('status') == 'in_progress'), None)
    if atual is None:
        # Entre uma etapa e outra: vale a última que já terminou.
        feitas = [p for p in passos if p.get('status') == 'completed']
        atual = feitas[-1] if feitas else None
    nome = (atual or {}).get('name', '')
    for chave, rotulo, de, ate in ETAPAS:
        if chave == nome:
            return rotulo, de, ate
    return 'Preparando a publicação', 0, 12


def andamento():
    """O estado da publicação, pronto para a tela. Ver o docstring do módulo."""
    em_cache = cache.get(CHAVE_CACHE)
    if em_cache is not None:
        return em_cache

    workflow = getattr(settings, 'GITHUB_LP_WORKFLOW', 'frontend-build-deploy.yml')
    runs = _get(f'actions/workflows/{workflow}/runs?per_page=10').get('workflow_runs') or []
    agora = datetime.now(tz.utc)
    tipica = _duracao_tipica(runs)
    na_fila = sum(1 for r in runs if r.get('status') in ('queued', 'waiting', 'pending', 'requested'))

    ativo = next((r for r in runs if r.get('status') == 'in_progress'), None)
    if ativo is None:
        ativo = next((r for r in runs if r.get('status') in ('queued', 'waiting', 'pending', 'requested')), None)

    if ativo is not None:
        ini = _data(ativo.get('run_started_at')) or _data(ativo.get('created_at')) or agora
        decorrido = max(0, int((agora - ini).total_seconds()))
        if ativo.get('status') == 'in_progress':
            rotulo, de, ate = _etapa_atual(ativo['id'])
            # Dentro da faixa da etapa, avança com o tempo — nunca chega a 100
            # antes de o GitHub dizer que terminou.
            pelo_tempo = min(99, int(decorrido / tipica * 100)) if tipica else de
            progresso = max(de, min(ate, pelo_tempo))
            estado = 'publicando'
        else:
            rotulo, progresso, estado = 'Na fila para publicar', 2, 'na_fila'
        dados = {
            'estado': estado, 'etapa': rotulo, 'progresso': progresso,
            'decorrido_s': decorrido, 'estimativa_s': tipica,
            'restante_s': max(0, tipica - decorrido),
            'na_fila': max(0, na_fila - (1 if estado == 'na_fila' else 0)),
            'iniciado_em': ativo.get('run_started_at') or ativo.get('created_at'),
        }
    else:
        ultimo = runs[0] if runs else None
        fim = _data((ultimo or {}).get('updated_at'))
        dados = {
            'estado': ('no_ar' if (ultimo or {}).get('conclusion') == 'success' else 'falhou') if ultimo else 'parado',
            'etapa': '', 'progresso': 100, 'decorrido_s': 0, 'estimativa_s': tipica, 'restante_s': 0,
            'na_fila': 0,
            'terminado_em': (ultimo or {}).get('updated_at'),
            'terminou_ha_s': int((agora - fim).total_seconds()) if fim else None,
        }
    cache.set(CHAVE_CACHE, dados, 5)
    return dados
