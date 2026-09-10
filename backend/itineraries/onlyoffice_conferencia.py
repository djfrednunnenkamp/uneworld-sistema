"""CONFERÊNCIA DA LIGAÇÃO COM O ONLYOFFICE — por que o documento não grava.

===========================================================================
O PROBLEMA QUE ISTO RESOLVE
===========================================================================
Quando algo está errado na ligação com o Document Server, o editor mostra
sempre a MESMA frase, sem dizer o que é:

    "O documento não pode ser gravado. Verifique as configurações de conexão
     ou entre em contato com o administrador."

E o "administrador" não tinha o que verificar: o callback recusa com
`{"error": 1}` — é o que o protocolo do OnlyOffice espera — e a razão da recusa
não ficava em lugar nenhum. São quatro razões possíveis (documento inexistente,
OnlyOffice sem configuração, JWT inválido, falha ao baixar o arquivo editado) e
não havia como saber qual.

Duas coisas mudaram por causa disso: os callbacks passaram a REGISTRAR o motivo
(`onlyoffice.recusar_callback`), e este módulo confere a ligação inteira, dos
dois lados, dizendo em português o que está quebrado.

===========================================================================
POR QUE CONFERIR OS DOIS SENTIDOS
===========================================================================
A ligação tem dois sentidos independentes, e os dois têm de funcionar:

  Django → DS    para pedir conversão e miniatura. Usa `ONLYOFFICE_DS_URL`.
  DS → Django    para BAIXAR o documento e para CHAMAR o callback ao salvar.
                 Usa `ONLYOFFICE_BACKEND_URL`, um endereço que precisa ser
                 alcançável de DENTRO do container do DS (no compose,
                 "http://backend:8000") — o endereço público do navegador
                 normalmente NÃO serve.

O segundo é o que quebra na prática, porque é o único que não se testa abrindo
o navegador. É também o que produz os dois erros juntos que o cliente relatou
em 10/09/2026: "erro ao baixar arquivo" (o DS não conseguiu buscar o documento)
e "o documento não pode ser gravado" (nem chamar o callback).

Para provar esse sentido, pedimos ao DS que converta o `/healthz` — endereço
público, e já isento do redirect para HTTPS (`SECURE_REDIRECT_EXEMPT`) justo
para o DS poder falar HTTP interno com o Django. Se o DS conseguir buscar e
converter, o caminho de volta está de pé; se devolver -4, ele não alcança o
Django; se devolver -5, o segredo JWT dos dois lados é diferente.
"""
import json
import time
import urllib.error
import urllib.request

from django.conf import settings

from . import onlyoffice

# Códigos de erro do ConvertService.ashx do OnlyOffice, com o que cada um
# significa PARA ESTA CONFERÊNCIA (a lista oficial é mais longa; o que importa
# aqui é separar "não me alcança" de "segredo errado" de "não soube converter").
ERRO_DE_CONVERSAO = {
    -1: 'erro desconhecido na conversão',
    -2: 'a conversão passou do tempo limite',
    -3: 'erro na conversão do arquivo',
    -4: 'o Document Server NÃO conseguiu baixar o arquivo do Django',
    -5: 'senha/token incorreto — o segredo JWT dos dois lados é diferente',
    -6: 'erro no banco de dados do Document Server',
    -7: 'erro na entrada da conversão',
    -8: 'token expirado ou inválido',
}


def diagnostico_da_conversao(codigo):
    """Frase de diagnóstico para um código de erro do ConvertService."""
    motivo = ERRO_DE_CONVERSAO.get(codigo, f'erro não catalogado ({codigo})')
    if codigo == -4:
        return (f'{motivo}. ONLYOFFICE_BACKEND_URL está como '
                f'"{getattr(settings, "ONLYOFFICE_BACKEND_URL", "")}" — esse endereço '
                'precisa responder de DENTRO do container do Document Server (no '
                'compose, "http://backend:8000"; o endereço público do navegador '
                'normalmente não serve).')
    if codigo in (-5, -8):
        return (f'{motivo}. Confira se o ONLYOFFICE_JWT_SECRET do Django é o mesmo '
                'JWT_SECRET do serviço onlyoffice no compose.')
    return motivo


def _pedir_conversao(url, *, timeout=30):
    """Pede ao DS que converta o conteúdo de `url`. Devolve (ok, detalhe)."""
    payload = {
        'async': False,
        # A chave identifica a conversão no DS; muda a cada conferência para não
        # receber de volta o resultado guardado de uma tentativa anterior.
        'key': 'conferencia-%d' % time.time(),
        'filetype': 'txt',
        'outputtype': 'docx',
        'title': 'conferencia.txt',
        'url': url,
    }
    secret = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '')
    body = dict(payload)
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json',
               'User-Agent': onlyoffice.AGENTE_HTTP}
    if secret:
        body['token'] = onlyoffice.jwt_encode(payload, secret)
        headers['Authorization'] = 'Bearer ' + onlyoffice.jwt_encode({'payload': payload}, secret)
    endpoint = f'{settings.ONLYOFFICE_DS_URL.rstrip("/")}/ConvertService.ashx'
    try:
        req = urllib.request.Request(endpoint, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resultado = json.loads(resp.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        return False, f'o Document Server respondeu HTTP {e.code} ao pedido de conversão'
    except Exception as e:
        return False, f'não foi possível falar com o Document Server: {e}'

    if resultado.get('error') is not None:
        try:
            codigo = int(resultado['error'])
        except (TypeError, ValueError):
            return False, f'resposta de erro inesperada: {resultado!r}'
        return False, diagnostico_da_conversao(codigo)
    if resultado.get('fileUrl'):
        return True, 'o Document Server baixou o arquivo do Django e devolveu a conversão'
    return False, f'resposta sem arquivo e sem erro: {resultado!r}'


def conferir_allowed_hosts(*, timeout=10):
    """O Django ACEITA uma requisição vinda pelo `ONLYOFFICE_BACKEND_URL`?

    Esta é a conferência que encontrou o problema da produção da UneWorld em
    10/09/2026, e é a mais direta de todas: não depende do Document Server
    estar de pé. O Django chama o SEU PRÓPRIO `/healthz` pelo endereço que ele
    manda o DS usar — mesma URL, mesmo cabeçalho `Host` — e vê o que volta.

    Um 400 aqui é `DisallowedHost`: o nome do serviço (ex.: "backend") não está
    no `ALLOWED_HOSTS`, e o Django recusa ANTES de chegar a qualquer view. Todas
    as pontas caem juntas, e nenhuma mensagem do editor diz isso.
    """
    backend = getattr(settings, 'ONLYOFFICE_BACKEND_URL', '') or ''
    if not backend:
        return None, 'não conferido (falta ONLYOFFICE_BACKEND_URL)'

    from urllib.parse import urlparse
    host = (urlparse(backend).hostname or '?').strip()
    try:
        with urllib.request.urlopen(f'{backend.rstrip("/")}/healthz', timeout=timeout) as r:
            codigo = r.status
    except urllib.error.HTTPError as e:
        codigo = e.code
    except Exception as e:
        return False, (f'não alcancei {backend} de dentro do próprio Django — o nome '
                       f'"{host}" resolve nesta rede? ({e})')

    if codigo == 400:
        return False, (f'o Django RECUSOU a requisição com 400: "{host}" não está no '
                       f'ALLOWED_HOSTS. É o cabeçalho Host que o Document Server envia, '
                       f'então o download do documento e o callback de salvar levam 400 '
                       f'antes de chegar a qualquer view. Acrescente "{host}" ao '
                       f'ALLOWED_HOSTS do .env.')
    if codigo != 200:
        return False, f'o /healthz respondeu HTTP {codigo} por este endereço'
    return True, f'o Django aceita requisições com Host "{host}"'


def conferir(*, timeout=30):
    """Confere a ligação inteira. Devolve uma lista de (titulo, ok, detalhe).

    `ok` é None quando não houve o que conferir — uma etapa que depende de outra
    que já falhou. Nem sucesso nem falha: não chegou a acontecer.
    """
    ds = getattr(settings, 'ONLYOFFICE_DS_URL', '') or ''
    backend = getattr(settings, 'ONLYOFFICE_BACKEND_URL', '') or ''
    segredo = getattr(settings, 'ONLYOFFICE_JWT_SECRET', '') or ''

    ok_hosts, detalhe_hosts = conferir_allowed_hosts(timeout=min(timeout, 10))
    saida = [
        ('ONLYOFFICE_DS_URL', bool(ds), ds or 'VAZIO — o editor não abre sem isto'),
        ('ONLYOFFICE_BACKEND_URL', bool(backend),
         backend or 'VAZIO — sem isto o DS não sabe de onde baixar o documento nem onde salvar'),
        # O segredo é opcional no código (dev sem DS), mas o callback é
        # fail-closed: sem segredo, NENHUM salvamento é aceito.
        ('ONLYOFFICE_JWT_SECRET', bool(segredo),
         'definido' if segredo else 'VAZIO — todo salvamento será recusado (o callback exige o JWT)'),
        ('ALLOWED_HOSTS aceita o endereço de volta', ok_hosts, detalhe_hosts),
    ]

    if not ds:
        saida.append(('Django -> Document Server (miniaturas)', None,
                      'não conferido (falta ONLYOFFICE_DS_URL)'))
        saida.append(('Document Server -> Django', None, 'não conferido (falta ONLYOFFICE_DS_URL)'))
        return saida

    # ── Django → DS ──
    alcanca_ds = False
    try:
        # Com User-Agent explícito: sem ele a Cloudflare que fica na frente do DS
        # responde 403 e a conferência acusaria um serviço saudável de estar fora.
        pedido = urllib.request.Request(f'{ds.rstrip("/")}/healthcheck',
                                        headers={'User-Agent': onlyoffice.AGENTE_HTTP})
        with urllib.request.urlopen(pedido, timeout=timeout) as r:
            corpo = r.read().decode('utf-8', 'replace').strip().lower()
        alcanca_ds = 'true' in corpo
        saida.append(('Django -> Document Server (miniaturas)', alcanca_ds,
                      'o Document Server respondeu que está saudável' if alcanca_ds
                      else f'respondeu algo inesperado no /healthcheck: {corpo[:80]!r}'))
    except Exception as e:
        saida.append(('Django -> Document Server (miniaturas)', False,
                      f'não alcancei {ds} — o serviço está de pé e a porta acessível? ({e})'))

    # ── DS → Django ──
    # Este é o sentido que a EDIÇÃO usa (baixar o documento e salvar). O de cima
    # serve só para as miniaturas; medi-lo primeiro é conveniência, não
    # pré-requisito — mas a conversão é o único jeito de provar este daqui, e
    # ela é pedida AO DS.
    if not alcanca_ds:
        saida.append(('Document Server -> Django', None,
                      'não conferido (o Django não alcança o Document Server)'))
    elif not backend:
        saida.append(('Document Server -> Django', None,
                      'não conferido (falta ONLYOFFICE_BACKEND_URL)'))
    else:
        ok, detalhe = _pedir_conversao(f'{backend.rstrip("/")}/healthz', timeout=timeout)
        saida.append(('Document Server -> Django', ok, detalhe))
    return saida
