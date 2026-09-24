"""Disparo do rebuild + deploy do site público (`uneworld-lp`).

O site é ESTÁTICO: lê a intranet só no build (GitHub Actions) e vai para o S3
como HTML pronto. Nada que muda aqui aparece lá até um build rodar.

Até 24/09/2026 o build só era disparado à mão — o "Salvar e Publicar" do
Editar site, ou o "Publicar no site" da tela do roteiro. Publicar um roteiro
tirava a foto dele no banco e parava ali: quem não clicava no segundo botão
deixava o roteiro fora do site (foi o caso do roteiro 21, em 05/09). Agora
publicar e despublicar roteiro disparam o build sozinhos
(`disparar_em_segundo_plano`), e os botões manuais continuam como reserva.

Rajadas não viram uma fila de builds: o workflow do site tem `concurrency`,
então enquanto um build roda fica no máximo UM esperando — e ele já lê o estado
mais novo quando começa.
"""
import logging
from threading import Thread

import requests
from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)


class PublicacaoNaoConfigurada(Exception):
    """Faltam `GITHUB_TOKEN`/`GITHUB_LP_REPO` no .env do servidor."""


class FalhaNaPublicacao(Exception):
    """O GitHub não aceitou (ou não respondeu) o disparo."""


def disparar_build_do_site(motivo=''):
    """Pede ao GitHub Actions o build do site. Levanta `PublicacaoNaoConfigurada`
    ou `FalhaNaPublicacao`; sem exceção, o build foi aceito (entra na fila)."""
    token = getattr(settings, 'GITHUB_TOKEN', '')
    repo = getattr(settings, 'GITHUB_LP_REPO', '')
    workflow = getattr(settings, 'GITHUB_LP_WORKFLOW', 'frontend-build-deploy.yml')
    branch = getattr(settings, 'GITHUB_LP_BRANCH', 'master')
    if not token or not repo:
        raise PublicacaoNaoConfigurada()

    url = f'https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches'
    try:
        resp = requests.post(
            url,
            json={'ref': branch},
            headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.exception('[PUBLICAR SITE] falha ao chamar o GitHub (%s): %s', motivo, e)
        raise FalhaNaPublicacao('Falha ao contatar o GitHub.') from e

    if resp.status_code not in (200, 201, 204):
        logger.error('[PUBLICAR SITE] GitHub respondeu %s (%s): %s', resp.status_code, motivo, resp.text[:500])
        raise FalhaNaPublicacao(f'GitHub respondeu {resp.status_code}.')
    logger.info('[PUBLICAR SITE] build disparado (%s)', motivo)


def _disparar_sem_erro(motivo):
    try:
        disparar_build_do_site(motivo)
    except PublicacaoNaoConfigurada:
        logger.info('[PUBLICAR SITE] disparo automático ignorado: GITHUB_TOKEN/GITHUB_LP_REPO ausentes (%s)', motivo)
    except FalhaNaPublicacao:
        pass  # já logado; o botão manual continua disponível
    except Exception:  # noqa: BLE001 — nada aqui pode derrubar quem chamou
        logger.exception('[PUBLICAR SITE] erro inesperado no disparo automático (%s)', motivo)


def disparar_em_segundo_plano(motivo=''):
    """O disparo automático — para quem NÃO pode falhar nem esperar por ele.

    Espera a transação confirmar (senão o build poderia ler o banco antes da
    foto nova existir) e roda numa thread: a resposta de "publicar" não fica
    presa aos até 15s do GitHub, e erro de rede não desfaz a publicação."""
    transaction.on_commit(
        lambda: Thread(target=_disparar_sem_erro, args=(motivo,), daemon=True).start()
    )
