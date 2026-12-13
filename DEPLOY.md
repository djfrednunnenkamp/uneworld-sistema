# Deploy no servidor (Ubuntu) — passo a passo

Este guia assume um servidor Ubuntu (20.04, 22.04 ou 24.04) limpo, acessado via
SSH, com um domínio já configurado na Cloudflare apontando para o IP desse
servidor. Cada comando é para colar exatamente como está.

## Visão geral de como funciona

A cada push para `main` ou `desenvolver` no GitHub, o repositório builda
automaticamente duas imagens Docker e publica no GitHub Container Registry
(GHCR):

- `ghcr.io/djfrednunnenkamp/uneworld-sistema-backend`
- `ghcr.io/djfrednunnenkamp/uneworld-sistema-frontend`

No servidor você **não precisa do código-fonte** — só de dois arquivos
(`docker-compose.prod.yml` e `.env`) que mandam o Docker baixar e rodar essas
imagens já prontas.

---

## Passo 1 — Conectar no servidor

Do seu computador:

```bash
ssh seu_usuario@IP_DO_SERVIDOR
```

Se for a primeira vez, ele vai pedir a senha (ou usar sua chave SSH, se
configurou uma na criação do servidor).

## Passo 2 — Atualizar o sistema

```bash
sudo apt update && sudo apt upgrade -y
```

## Passo 3 — Instalar o Docker

O Ubuntu já vem com uma versão antiga do Docker nos repositórios padrão — vamos
instalar a versão oficial direto do Docker:

```bash
# Remove versões antigas, se existirem (não dá erro se não tiver nenhuma)
sudo apt remove -y docker docker-engine docker.io containerd runc

# Dependências
sudo apt install -y ca-certificates curl gnupg

# Adiciona a chave oficial do Docker
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# Adiciona o repositório do Docker
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# Instala o Docker
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

Confirme que instalou certo:

```bash
docker --version
docker compose version
```

(Opcional, mas recomendado) Para não precisar de `sudo` em todo comando docker:

```bash
sudo usermod -aG docker $USER
```

Depois desse comando, **saia do SSH e conecte de novo** para o grupo valer.

## Passo 4 — Criar a pasta do projeto

```bash
sudo mkdir -p /opt/uneworld
sudo chown $USER:$USER /opt/uneworld
cd /opt/uneworld
```

## Passo 5 — Baixar os arquivos de configuração

Baixe direto do GitHub (substitua `desenvolver` por `main` se for usar a branch principal):

```bash
curl -O https://raw.githubusercontent.com/djfrednunnenkamp/uneworld-sistema/desenvolver/docker-compose.prod.yml
curl -O https://raw.githubusercontent.com/djfrednunnenkamp/uneworld-sistema/desenvolver/.env.example
mv .env.example .env
```

## Passo 6 — Tornar as imagens públicas no GitHub

Por padrão, as imagens que o GitHub Actions publica ficam **privadas** —
sem isso, o `docker compose pull` do passo 9 vai dar erro de permissão.

No navegador:
1. Acesse `https://github.com/djfrednunnenkamp?tab=packages`
2. Clique em `uneworld-sistema-backend`
3. No menu à direita, **Package settings**
4. Role até **Danger Zone → Change visibility → Public**
5. Repita os passos 2 a 4 para `uneworld-sistema-frontend`

(Alternativa, se preferir manter privado: gere um Personal Access Token com
escopo `read:packages` em github.com/settings/tokens e rode no servidor
`echo SEU_TOKEN | docker login ghcr.io -u SEU_USUARIO --password-stdin`
antes do passo 9.)

## Passo 7 — Preencher o `.env`

```bash
nano /opt/uneworld/.env
```

Gere uma `SECRET_KEY` forte (cole o resultado deste comando, rodado numa outra
aba do terminal, no lugar do valor de exemplo):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

Edite cada linha do `.env`:

| Variável | O que colocar |
|---|---|
| `SECRET_KEY` | O valor gerado acima |
| `TOTP_ENCRYPTION_KEY` | Chave da autenticação em duas etapas — gere com `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Sem ela o servidor **sobe assim mesmo**, com uma chave derivada da `SECRET_KEY`, e avisa (`core.W900` no `manage.py check`) — mas aí o 2FA de todo mundo morre junto com a `SECRET_KEY`. Publique a sua e guarde no cofre de senhas: perdê-la obriga todo mundo com 2FA a reconfigurar o aplicativo. |
| `TOTP_ISSUER` | Nome que aparece no aplicativo autenticador (padrão `UneWorld`) |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | Seu domínio, ex: `uneworld.com.br,www.uneworld.com.br` |
| `CORS_ALLOWED_ORIGINS` | `https://uneworld.com.br` (com https, sem barra no final) |
| `CSRF_TRUSTED_ORIGINS` | mesmo valor de `CORS_ALLOWED_ORIGINS` |
| `DB_NAME` / `DB_USER` | pode deixar os valores padrão (`uneworld`) |
| `DB_PASSWORD` | uma senha forte qualquer — só é usada entre os containers |
| `HTTP_PORT` | `80` (a Cloudflare vai apontar para essa porta) |
| `RESEND_API_KEY` | sua chave da Resend (resend.com/api-keys) |
| `RESEND_FROM_EMAIL` | o remetente que aparece nos e-mails |
| `FRONTEND_URL` / `BACKEND_URL` | `https://uneworld.com.br` (seu domínio, com https) |
| `RESEND_WEBHOOK_SECRET` | deixe vazio por agora — veremos no Passo 12 |
| `MAXMIND_*` | opcional, deixe vazio se não usar geolocalização por IP |

Salve com `Ctrl+O`, Enter, e saia com `Ctrl+X`.

## Passo 8 — Configurar o firewall

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw enable
```

Confirme com `y` quando ele perguntar. Verifique com `sudo ufw status`.

> Não abra as portas do Postgres (5432) ou do backend (8000) — elas só
> precisam ser visíveis entre os containers, nunca da internet.

## Passo 9 — Subir o sistema

```bash
cd /opt/uneworld
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

O primeiro `pull` baixa as imagens (pode demorar alguns minutos). O `up -d`
sobe tudo em segundo plano. Acompanhe os logs até ver o Daphne subir:

```bash
docker compose -f docker-compose.prod.yml logs -f backend
```

Quando aparecer `Starting Daphne (ASGI) na porta 8000`, está pronto. Saia do
log com `Ctrl+C` (isso não para o container, só sai da visualização).

## Passo 10 — Criar o usuário administrador

```bash
docker compose -f docker-compose.prod.yml exec backend python manage.py createsuperuser
```

Preencha e-mail e senha quando pedir.

## Passo 11 — Configurar a Cloudflare

No painel da Cloudflare, para o domínio:

1. **DNS** → adicione um registro `A` apontando para o IP do servidor, com a
   nuvem **laranja** (proxy ativado).
2. **SSL/TLS → Overview** → modo **"Flexible"**. Isso é essencial: significa
   que o visitante acessa via HTTPS na Cloudflare, e a Cloudflare conversa
   com seu servidor via HTTP simples (porta 80, exatamente o que o
   `docker-compose.prod.yml` expõe). O backend já está preparado para
   reconhecer isso (cabeçalho `X-Forwarded-Proto`).

Espere alguns minutos para o DNS propagar e acesse `https://seu-dominio.com.br`
— deve aparecer a tela de login do sistema.

## Passo 12 — Rastreamento de entrega/leitura de e-mail (opcional)

Agora que o domínio está público, dá para ativar os indicadores de "entregue"
e "lido" na tela de e-mails:

1. Acesse `https://resend.com/webhooks` → **Add Webhook**
2. URL: `https://seu-dominio.com.br/api/agenda/resend-webhook/`
3. Eventos: `email.sent`, `email.delivered`, `email.bounced`, `email.delivery_delayed`, `email.opened`
4. Copie o **Signing Secret** gerado
5. No servidor: `nano /opt/uneworld/.env`, preencha `RESEND_WEBHOOK_SECRET` com esse valor
6. `docker compose -f docker-compose.prod.yml up -d` (recria o backend com a variável nova)

## Pronto — checklist final

- [ ] `https://seu-dominio.com.br` abre a tela de login
- [ ] Login com o superusuário criado no Passo 10 funciona
- [ ] Envio de e-mail funciona (teste em Configurações → convidar um usuário, por exemplo)
- [ ] `docker compose -f docker-compose.prod.yml ps` mostra os 4 containers (`db`, `redis`, `backend`, `frontend`) como `Up`

---

## Atualizar para uma versão nova

Sempre que houver um novo push em `main`/`desenvolver`, uma nova imagem é
publicada automaticamente. No servidor:

```bash
cd /opt/uneworld
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

O backend roda `migrate` e `collectstatic` automaticamente a cada subida —
não precisa fazer nada manual.

## Backup do banco de dados

O Postgres guarda os dados num volume Docker (`db_data`), que sobrevive a
`up`/`down`, mas é bom ter backups externos:

```bash
docker compose -f docker-compose.prod.yml exec db pg_dump -U uneworld uneworld > backup_$(date +%Y%m%d).sql
```

Rode isso periodicamente (ex: via `cron`) e copie o arquivo para fora do
servidor (outro disco, S3, etc.).

## Comandos úteis do dia a dia

```bash
# Ver os containers rodando
docker compose -f docker-compose.prod.yml ps

# Ver logs de um serviço específico
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml logs -f frontend

# Reiniciar tudo
docker compose -f docker-compose.prod.yml restart

# Parar tudo (sem apagar dados)
docker compose -f docker-compose.prod.yml down

# Abrir um shell Django dentro do container (ex: para rodar comandos manuais)
docker compose -f docker-compose.prod.yml exec backend python manage.py shell
```

## Word, Excel e PowerPoint não abrem (ou não gravam)

O editor do navegador é o **OnlyOffice Document Server**, que sobe junto no
compose. Quando algo está errado na ligação com ele, o editor mostra sempre a
mesma frase — *"O documento não pode ser gravado. Verifique as configurações de
conexão ou entre em contato com o administrador"* — e às vezes também *"Erro ao
baixar arquivo"*. Ela não diz o que é. Este comando diz:

```bash
docker compose -f docker-compose.prod.yml exec backend python manage.py conferir_onlyoffice
```

Ele confere as três variáveis e os **dois sentidos** da ligação, e aponta o
culpado. As três variáveis ficam no `.env`:

| Variável | O que é | Valor típico |
|---|---|---|
| `ONLYOFFICE_DS_URL` | endereço **público** do Document Server (é por onde o **navegador** o acessa) | `https://office-intranet.uneworld.com.br` |
| `ONLYOFFICE_BACKEND_URL` | endereço deste backend alcançável **de dentro** do container do DS | `http://backend:8000` |
| `ONLYOFFICE_JWT_SECRET` | segredo compartilhado entre o backend e o DS (a **mesma** variável alimenta os dois) | `openssl rand -hex 32` |

Os erros mais comuns, na ordem em que aparecem na vida real:

- **o nome do serviço não está no `ALLOWED_HOSTS`** — foi a causa na produção da
  UneWorld em 10/09/2026, e é a mais traiçoeira. O DS chama o Django como
  `http://backend:8000`, então o cabeçalho `Host` das requisições dele é
  `backend:8000`. Sem `backend` no `ALLOWED_HOSTS`, o Django responde **400
  (DisallowedHost) antes de qualquer view** — e as duas pontas caem juntas: o
  download do documento ("Erro ao baixar arquivo") e o callback de salvar ("O
  documento não pode ser gravado"). Nada no `.env` sugeria isso: quem escreve
  `ALLOWED_HOSTS` pensa em quem acessa de fora, e este é um chamador de dentro
  da rede do compose. **Desde 10/09/2026 o `settings.py` acrescenta esse host
  sozinho**, derivado do próprio `ONLYOFFICE_BACKEND_URL` — mas num servidor com
  imagem antiga o sintoma é este, e a saída é acrescentar `backend` à lista;
- **`ONLYOFFICE_BACKEND_URL` com `localhost` ou `host.docker.internal`** — de
  dentro do container do DS, `localhost` é ele mesmo, e `host.docker.internal`
  só existe no Docker Desktop (Windows/Mac). Num servidor Linux, use o nome do
  serviço: `http://backend:8000`;
- **segredo vazio** — o editor abre, o documento não carrega e o salvamento é
  recusado. Desde 10/09/2026 o sistema recusa antes: a tela diz "a edição no
  navegador ainda não está configurada neste servidor" e oferece o download, em
  vez de abrir um editor que não funciona;
- **segredo diferente dos dois lados** — o `JWT_SECRET` do serviço `onlyoffice`
  lê a mesma variável do `.env`, então isso só acontece se o container do DS não
  foi recriado depois de trocar o segredo (`up -d` resolve).

Depois de mexer no `.env`, recrie os dois containers:

```bash
docker compose -f docker-compose.prod.yml up -d backend onlyoffice
```

Quando o problema é de outra natureza, o motivo da recusa agora fica no log do
backend (`logs -f backend`, procure por "OnlyOffice: salvamento recusado").

### As miniaturas dos documentos não aparecem

Miniatura é o único recurso que usa o sentido **Django → Document Server** (o
Django pede a conversão da primeira página). A edição não passa por ele, então
o `conferir_onlyoffice` separa os dois: se só esse sentido falhar, ele diz "a
edição funciona, o que falhou afeta só as miniaturas".

O caso conhecido é a **Cloudflare na frente do domínio do DS**: ela recusa com
403 (`error code: 1010`) quem chega sem `User-Agent` de cliente conhecido, e o
pedido de conversão saía com o padrão do Python. O sintoma era invisível — o
código engole a exceção e devolve "sem miniatura". Corrigido em 10/09/2026: as
chamadas ao DS se identificam como `UneWorld-Intranet/1.0`.

## Mapas do roteiro — nenhuma chave, nenhuma variável

**Não há nada a configurar no `.env` para o mapa funcionar.** Os quatro serviços
que ele usa são abertos e não pedem cadastro, conta nem token:

| Serviço | Para quê | Host |
|---|---|---|
| **OpenFreeMap** | estilos Claro, Liberty e Escuro — serve o estilo, os tiles vetoriais, os sprites e as fontes, tudo de um host só | `tiles.openfreemap.org` |
| **ArcGIS World Imagery** (Esri) | o **satélite**, que é o estilo PADRÃO do sistema, e a camada de rótulos | `server.arcgisonline.com` |
| **OpenStreetMap** | o estilo de ruas em raster | `tile.openstreetmap.org` |
| **Nominatim** | procurar um lugar pelo nome e o endereço de uma coordenada | `nominatim.openstreetmap.org` |

**O que o deploy precisa ter (e já tem):** os quatro hosts liberados na
`Content-Security-Policy` do nginx do front (`img-src` e `connect-src`, em
`Uni_Front/nginx.conf`). Se o mapa abrir **cinza, sem nenhum erro visível**, é
quase sempre CSP: confira se o proxy da frente (Nginx Proxy Manager, Cloudflare)
não está injetando uma CSP **própria** por cima — a do nginx da imagem já está
correta, mas uma segunda, mais restritiva, ganha.

**Sobre o uso sem chave:** funciona e é legítimo, mas os três provedores de tile
são serviços de comunidade ou públicos, com política de uso justo — quem abusa é
bloqueado, sem aviso. Para o volume de uma operadora isso não é problema. Se um
dia o mapa ficar lento ou parar só em produção (e a CSP estiver certa), o
caminho é contratar tiles com chave (MapTiler, Mapbox) ou servir os próprios —
`Uni_Front/src/utils/mapTiles.js` concentra os endereços num lugar só.

> **`MAXMIND_ACCOUNT_ID` / `MAXMIND_LICENSE_KEY` não são do mapa.** Elas servem
> só para o comando `update_geoip`, que baixa a base GeoLite2 usada para mostrar
> a cidade aproximada de um login no Log do Sistema. São **opcionais**: sem a
> base, `locate_ip` devolve vazio e o resto segue igual — nada quebra, o login só
> não mostra de onde veio.

## Vídeos da Galeria (FFmpeg)

Todo vídeo enviado à Galeria gera **duas versões** para tocar em qualquer navegador,
além de uma **thumbnail** real:
- **MP4 / H.264 Constrained Baseline** (`avc1`, sem B-frames, refs=1, CABAC off, level
  4.0, yuv420p, AAC-LC, `+faststart`) — o **padrão de download** (máxima compatibilidade:
  abre até em decodificadores mínimos como o openh264, aparelhos antigos, TVs).
- **WebM / VP8 + Vorbis** — **para Linux**. É a combinação que abre no **reprodutor
  padrão do Ubuntu** (GStreamer): `vp8dec`/`vorbisdec` vêm em `plugins-good`/`base`,
  presentes em TODO Ubuntu. VP9/Opus e H.264 exigem `plugins-bad`/`libav`, que **não**
  vêm por padrão (comprovado: `gst-discoverer` reporta "Missing plugins" p/ VP9 num
  Ubuntu stock). O **download** de um cliente Linux escolhe o WebM automaticamente.

O `ffmpeg`/`ffprobe` já vêm **instalados na imagem do backend** (ver `Dockerfile`) —
o build estático inclui `libx264`, `libvpx` (VP8), `libvorbis` e o AAC nativo.

- **Como processa:** logo após o upload, um vídeo entra como `processando` e uma
  thread de fundo converte MP4 → WebM (VP8 é mais lento; a barra mostra as etapas
  "Preparando a versão MP4" / "…compatível com navegadores Linux"). O card vira ▶
  (pronto) ou "Falha no vídeo" sozinho, via WebSocket. Se o **WebM falhar**, o vídeo
  ainda fica pronto com o MP4 (best-effort). Desligue o WebM com `VIDEO_MAKE_WEBM=0`
  se a CPU do servidor não comportar.
- **Recuperar/reprocessar** (fila, presos, falhados, antigos e **gerar o WebM que
  falta** nos vídeos que só têm MP4):
  ```bash
  # Ver o que falta dos antigos (sem alterar nada)
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --legacy --dry-run
  # Migrar os antigos em lotes + destravar presos há >30min
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --legacy --requeue-stuck 30
  # Gerar SÓ o WebM ausente (mantém o MP4/thumbnail):
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --missing-webm --dry-run
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --missing-webm
  # Regenerar WebM que NÃO é VP8 (ex.: VP9 antigo → VP8, mantém o MP4):
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --webm-outdated
  # Regenerar TODAS as versões (MP4 + WebM) de um item:
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --id 123 --all-formats
  # Retentar os que falharam
  docker compose -f docker-compose.prod.yml exec backend \
      python manage.py reprocess_videos --failed
  ```
  O comando é **idempotente** e pode rodar por cron (ex.: `--pending --requeue-stuck 30`
  a cada 5 min) em servidores com muito volume, ou com `VIDEO_PROCESS_INLINE=0`
  quando quiser tirar a conversão do processo web.
- **Download em dois níveis:** o botão "Baixar vídeo" baixa **imediatamente** a versão
  padrão (MP4 CBP, já pronta — sem nova conversão). "Opções avançadas…" abre um modal
  para exportar em outro **formato/codec/resolução/qualidade** (MP4 h264/HEVC/AV1, WebM
  VP9/AV1, MOV h264/HEVC/ProRes, MKV) — geradas **sob demanda**, com **cache** por
  configuração (`VideoExport`, dedup por hash, expira em `VIDEO_EXPORT_EXPIRY_DAYS`).
  Só ENUMS da allowlist do backend (nunca args de FFmpeg do cliente). Manutenção:
  ```bash
  python manage.py video_exports --purge-expired     # limpa exports vencidos (cron)
  python manage.py video_exports --requeue-stuck      # recupera presos
  python manage.py video_exports --process-pending    # fila (se VIDEO_PROCESS_INLINE=0)
  ```
  Limites (anti-DoS): `VIDEO_EXPORT_MAX_PER_USER` (3), `VIDEO_EXPORT_MAX_TOTAL` (6),
  `VIDEO_EXPORT_TIMEOUT` (3600s). AV1 é lento (`VIDEO_AV1_CPU_USED`).
- **Nome do download:** o arquivo baixado recebe um nome BONITO montado dos metadados
  da Galeria — `Tipo - Cidade - País - Descrição - ID.ext` (partes ausentes são
  puladas; o ID vai por último). É calculado no download (editar metadados muda o
  próximo nome, sem mover arquivo). O storage continua usando nomes internos uuid;
  o `Content-Disposition` traz `filename` (ASCII) + `filename*` (UTF-8, com acentos).
- **Limite de upload:** o limite do sistema é 200 MB por vídeo. O **proxy reverso**
  na frente do backend (nginx/Cloudflare) precisa aceitar corpos desse tamanho —
  no nginx: `client_max_body_size 210m;` e um `proxy_read_timeout` folgado para
  uploads grandes. O `/media` já é servido com **HTTP Range** (nginx nativo), o que
  permite o *seek* no player.
- **Progresso real + recuperação:** a interface mostra barra/etapa/tempo restante
  (via `-progress` do FFmpeg + polling do endpoint `/status/`, com WebSocket para o
  instantâneo). Um vídeo que trava (thread/processo morto) é detectado por
  **heartbeat** e recuperado — pelo `--requeue-stuck`, e também sozinho quando o
  modal consulta o `/status/`. Nada fica "Processando…" para sempre.
- **FFmpeg não encontrado pelo Django:** se o processo Django subiu com um `PATH`
  diferente (ex.: ffmpeg em `~/.local/bin` e o serviço sem esse dir), o upload é
  aceito mas o vídeo vai para `failed` na hora (fail-fast, com mensagem clara) — não
  fica preso. Aponte o binário com `FFMPEG_BINARY=/caminho/ffmpeg` e
  `FFPROBE_BINARY=/caminho/ffprobe` no `.env` e **reinicie** o backend. Confira o que
  o processo resolve com `manage.py reprocess_videos` (ele imprime os caminhos).
- **Ajustes finos** (`.env`, opcionais): `VIDEO_TARGET_FPS` (30), `VIDEO_MAX_HEIGHT`
  (1080, não amplia), `VIDEO_CRF` (23), `VIDEO_PRESET` (medium), `FFMPEG_TIMEOUT`,
  `VIDEO_STUCK_HEARTBEAT_SECONDS` (120), `VIDEO_MAX_PROCESSING_ATTEMPTS` (3);
  WebM (VP8): `VIDEO_MAKE_WEBM` (1), `VIDEO_VP8_CRF` (10), `VIDEO_VP8_BITRATE` (1M),
  `VIDEO_VP8_CPU_USED` (2, 0=melhor/lento…5=rápido), `VIDEO_VP8_DEADLINE` (good), `VIDEO_WEBM_TIMEOUT` (3600).

### Vídeo não abre no Ubuntu ("Não há suporte a este Codec… h264")

Esse erro é do **reprodutor/navegador do usuário**, não do arquivo: o computador não
tem o **decoder H.264** instalado. O MP4 pode estar 100% válido. **O sistema já
resolve isso sozinho:**

- **No Linux, o botão "Baixar vídeo" baixa a versão WebM (VP8/Vorbis) automaticamente**
  — ela abre no reprodutor padrão do Ubuntu **sem instalar nada** (codecs `vp8dec`/
  `vorbisdec` vêm de fábrica). Nada de escolher formato ou codec.
- No player dentro do sistema, se o MP4 não tocar, ele **troca sozinho** para o WebM.

Só se o usuário quiser tocar o **MP4** no reprodutor do Ubuntu (opcional):

- **VLC** (traz os próprios decoders):
  ```bash
  sudo apt update && sudo apt install vlc
  ```
- **Codecs do sistema (GStreamer)** — habilita H.264 no reprodutor padrão e nos navegadores:
  ```bash
  sudo apt update && sudo apt install \
    ubuntu-restricted-extras gstreamer1.0-libav \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly
  ```
  Pode ser necessário **fechar e reabrir** o navegador/reprodutor depois de instalar.

## Solução de problemas

**"https://seu-dominio.com.br" não abre / erro de conexão**
- Confira o DNS na Cloudflare (registro A correto, nuvem laranja)
- Confira o firewall: `sudo ufw status` deve mostrar `80/tcp ALLOW`
- Confira se os containers estão de pé: `docker compose -f docker-compose.prod.yml ps`

**Erro "too many redirects" no navegador**
- Confira se o SSL/TLS da Cloudflare está em **"Flexible"** (não "Full" nem "Strict") — com "Full"/"Strict" a Cloudflare espera HTTPS no servidor, que não existe aqui.

**`docker compose pull` falha com "denied" / "unauthorized"**
- As imagens ainda estão privadas — revise o Passo 6, ou faça `docker login ghcr.io` antes.

**Login dá "E-mail ou senha inválidos" mesmo com a senha certa**
- Confira se o backend está de pé: `docker compose -f docker-compose.prod.yml logs backend` — se não aparecer nada recente, ele pode ter caído; `docker compose -f docker-compose.prod.yml restart backend`.

**E-mails não chegam**
- Confira `RESEND_API_KEY` no `.env`
- Veja os logs: `docker compose -f docker-compose.prod.yml logs backend | grep RESEND`

**O agendador de prazos/aniversários não está enviando nada**
- Confira nos logs do backend se aparece a thread do agendador iniciando. Ela só inicia no processo principal (`RUN_SCHEDULER=1`, já configurado no `entrypoint.sh` da imagem — não precisa fazer nada manual).

---

## Build local (sem depender do GHCR)

Para testar mudanças no código antes de publicar, na sua máquina (não no
servidor):

```bash
cp .env.example .env   # ajuste os valores para localhost
docker compose build
docker compose up
```

## O que não foi testado neste ambiente

O build e a execução real dos containers foram desenhados e validados via
`python manage.py check`, `collectstatic` e `npx vite build` — mas o **build
Docker em si** (`docker build`, `docker compose up`) ainda não foi executado
de ponta a ponta, pois este ambiente de desenvolvimento não tem Docker
disponível. Recomenda-se acompanhar de perto a primeira subida em produção
(Passo 9) e observar os logs.
