# Autenticação em duas etapas (2FA)

Segundo fator por **aplicativo autenticador** (TOTP, RFC 6238) — Google
Authenticator, Microsoft Authenticator, Authy, 1Password, Bitwarden e qualquer
outro que leia um QR `otpauth://`. **Não há 2FA por SMS.**

O recurso é **opcional por padrão**: quem não ativa continua entrando como
sempre. Um administrador pode, porém, **exigir** o segundo fator de uma conta
específica (ver *Exigir 2FA de um usuário* abaixo).

---

## Como funciona, em uma frase

Com 2FA ativo, **a senha certa não é entrada**: ela devolve um *desafio* de vida
curta que não abre endpoint nenhum. A sessão só nasce depois do código.

---

## Fluxo do login

```
POST /api/users/login/            {email, senha}
   ├─ senha errada        → 400 "E-mail ou senha inválidos."   (igual a antes)
   ├─ senha certa, sem 2FA→ 200 {usuário}      + sessão criada
   └─ senha certa, com 2FA→ 200 {two_factor_required: true,
                                 challenge: "<token>",
                                 expires_in: 300,
                                 recovery_available: true}
                              ↑ SEM sessão. O desafio não autentica nada.

POST /api/users/login/2fa/        {challenge, code}
   ├─ código certo        → 200 {usuário}      + sessão criada (chave rotacionada)
   ├─ código errado       → 400 {error, attempts_left}
   └─ 5 erros / 5 minutos → 400 {challenge_expired: true} — recomeça pelo login
```

O desafio vive no **cache** (Redis em produção), nunca na sessão: enquanto ele
existe a pessoa não está autenticada, e uma sessão criada nesse meio seria meio
caminho para fixação de sessão. O `django.contrib.auth.login` da segunda etapa
gira a chave da sessão.

O aviso de que a conta tem 2FA só aparece **depois da senha conferida** — antes
disso a resposta é a mesma para todo mundo e não conta quem usa segundo fator.

---

## Endpoints

| Método | Rota | Quem pode | O que faz |
|---|---|---|---|
| `POST` | `/api/users/login/` | público | 1ª etapa (existente; agora pode devolver desafio) |
| `POST` | `/api/users/login/2fa/` | público (vale o desafio) | 2ª etapa — **única** porta para a sessão |
| `GET` | `/api/users/2fa/` | logado | status: ativo, desde quando, códigos restantes |
| `POST` | `/api/users/2fa/setup/` | logado + **senha** | começa a configuração; devolve segredo e URI |
| `DELETE` | `/api/users/2fa/setup/` | logado | descarta a configuração pendente |
| `POST` | `/api/users/2fa/confirm/` | logado | confirma com um código e **ativa**; devolve os códigos de recuperação |
| `POST` | `/api/users/2fa/recovery-codes/` | logado + **senha + código** | gera lista nova (invalida a anterior) |
| `POST` | `/api/users/2fa/disable/` | logado + **senha + código** | desativa |
| `POST` | `/api/users/<pk>/2fa/reset/` | `manage_users` + **senha do admin** + `confirm` | reset administrativo |

Rate limit por IP (`core/throttling.py`): `twofa_verify` 20/min na segunda etapa,
`twofa_manage` 10/min nas operações da conta. O limite **duro** da segunda etapa
é por desafio: 5 erros e ele é destruído.

Respostas **nunca** trazem segredo (fora o momento único da configuração), hash
ou detalhe da falha. Código errado, expirado, reutilizado e malformado devolvem
a mesma mensagem.

---

## Códigos de recuperação

* 10 códigos, formato `abcd-efgh`, alfabeto sem `0/O/1/I/l` (são digitados à mão).
* Guardados **só como hash** (mesmo hasher de senha do Django, comparação em
  tempo constante). A lista em texto existe uma vez, na tela que a gerou.
* Uso único, com `used_at`. O consumo é **atômico** (`UPDATE ... WHERE used_at IS
  NULL`): dois pedidos simultâneos com o mesmo código gastam um só.
* Gerar uma lista nova **apaga** a anterior (usada ou não).

---

## Segurança do segredo

* Cifrado em repouso com **Fernet** (`cryptography`), chave em
  `TOTP_ENCRYPTION_KEY` — variável própria, separada da `SECRET_KEY`.
* **Ausência da chave derruba o startup em produção** (`core/settings.py`). Em
  `DEBUG`, uma chave de desenvolvimento é derivada da `SECRET_KEY` para a máquina
  local funcionar sem configuração extra.
* Gerar:

  ```bash
  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```

* **Rotação sem parada** (a primeira chave cifra, as demais só decifram):

  ```bash
  # 1. .env: TOTP_ENCRYPTION_KEY=<nova>,<antiga>   → reinicie o serviço
  # 2. regrave tudo com a chave nova:
  python manage.py rotate_totp_key           # --dry-run para só contar
  # 3. tire a antiga do .env e reinicie
  ```

* **Backup:** a chave vale tanto quanto o banco. Se ela se perder, os segredos
  ficam ilegíveis e todo mundo com 2FA precisa reconfigurar o aplicativo (reset
  administrativo). Guarde no mesmo cofre da `SECRET_KEY`, e **não** no repositório.

### Relógio do servidor

TOTP é baseado em tempo. O servidor aceita ±1 janela (±30s) para o relógio do
celular. Se o **relógio do servidor** sair de sincronia, ninguém entra: mantenha
`systemd-timesyncd`/`chrony` ativo e o servidor em UTC.

---

## Validação do código

* 6 dígitos, janela de 30s, tolerância de 1 janela para cada lado.
* **Anti-replay:** guardamos o contador da última janela aceita; um código de
  janela igual ou anterior é recusado mesmo estando "certo". O mesmo código não
  entra duas vezes, nem em duas abas ao mesmo tempo.
* O algoritmo é o do `pyotp` — nada de criptografia escrita à mão.

---

## Modelagem

`users_api/models.py`:

* **`TwoFactorConfig`** (1‑1 com `User`): `is_enabled`, `secret_encrypted`,
  `pending_secret_encrypted` + `pending_created_at` (configuração em andamento,
  validade de 10 min), `last_totp_counter`, `key_version`, `enabled_at`,
  `last_used_at`.
* **`TwoFactorRecoveryCode`**: `code_hash`, `used_at`.

Migration: `users_api/0123_twofactorconfig_twofactorrecoverycode.py`.

O serializer geral do usuário expõe **apenas** `two_factor_enabled` (booleano) —
segredo, hashes e códigos não passam por ele.

---

## Front-end

| Arquivo | Papel |
|---|---|
| `src/utils/twofa.js` | peças puras (digitação, normalização, arquivo .txt) |
| `src/components/CodeInput.jsx` | campo de 6 casas: avanço automático, colar inteiro, backspace |
| `src/components/TwoFactorChallenge.jsx` | 2ª etapa do login |
| `src/components/TwoFactorSetupModal.jsx` | ativação em 3 passos (senha → QR → códigos) |
| `src/components/TwoFactorConfirmModal.jsx` | desativar / regerar códigos |
| `src/components/RecoveryCodes.jsx` | lista com copiar e baixar `.txt` |
| `src/components/TwoFactorSection.jsx` | seção em **Minha conta › Segurança** |

O QR é desenhado **no navegador** (`qrcode`, já era dependência) a partir da URI
`otpauth://` — o segredo não passa por serviço de terceiro para virar imagem.

---

## Exigir 2FA de um usuário

Em **Usuários › editar › Travas do usuário**, o administrador liga *"Exigir
autenticação de dois fatores"* (`UserPermissions.require_two_factor`).

**Quem já está com o sistema aberto não é derrubado.** A exigência vale **do
próximo login em diante**: a sessão que existia antes continua valendo e a
pessoa recebe um aviso (`TwoFactorReminder`, sobre o `ChoiceModal` do sistema)
com duas saídas — *Configurar agora* ou *Deixar para depois*. Um clique do
administrador não pode expulsar alguém do meio de um contrato.

Como o servidor sabe a diferença: `require_two_factor_since` guarda quando a
chave foi ligada, e a sessão guarda `auth_at` (quando nasceu). Trava quando
`auth_at >= require_two_factor_since`. Sessão sem marca (anterior a este
recurso) só recebe o aviso — ela expira sozinha pela validade deslizante.

A partir daí, para aquela conta:

1. o login por senha **funciona** — é preciso entrar para poder configurar;
2. o front mostra a tela **"Proteja a sua conta para continuar"** no lugar do
   sistema (`TwoFactorGate`), com o assistente de configuração e a opção de sair;
3. o back **recusa toda chamada de API** com `403` e
   `two_factor_setup_required: true` (`core.middleware.TwoFactorRequiredMiddleware`).
   Ficam liberados só `/api/users/me/`, `/api/users/2fa/…`, `/api/users/login/…`
   e `/api/users/logout/` — o mínimo para cumprir a exigência e para sair —
   mais **duas leituras (GET)** de que a própria tela depende:
   `/api/config/branding/` (logo, favicon, título da aba e cores) e
   `/api/agenda/preferences/` (tema claro/escuro). Sem elas o aviso de segurança
   aparecia sem logo e com o tema errado, com cara de página quebrada; ler a
   identidade visual não é "usar o sistema", e gravar continua barrado;
4. ao confirmar o código, a exigência está cumprida e o sistema abre.

A trava é do **servidor**: contornar a tela não dá acesso a nada.

Dois campos parecidos, significados diferentes — não confundir:

| Campo | Onde aparece | Significa |
|---|---|---|
| `two_factor_required` | resposta do **login** | falta a segunda etapa AGORA (vem com `challenge`) |
| `require_two_factor` | dados do **usuário** | o admin exige que esta conta configure o 2FA |
| `two_factor_blocked` | dados do **usuário** | ESTA sessão está travada agora (é o que a tela obedece) |
| `two_factor_enabled` | dados do **usuário** | já está configurado |

---

## Quando o usuário perde o acesso

1. **Perdeu o celular, tem os códigos** → entra com um código de recuperação e
   configura um aplicativo novo (desativar + ativar).
2. **Perdeu tudo** → um administrador com `manage_users` usa o **reset
   administrativo**. Ele **desliga** o 2FA; não vê o segredo, não gera código no
   lugar da pessoa, não reaproveita o autenticador antigo. A pessoa configura de
   novo no próximo acesso. A ação fica na auditoria com quem fez, para quem,
   quando e de qual IP.

**Redefinir a senha NÃO desliga o 2FA** (coberto por teste). Quem redefine a
senha continua caindo na segunda etapa.

---

## Testes

```bash
# back-end (49 testes)
cd Uni_Back/backend && python manage.py test users_api.tests_twofa

# front-end (peças puras)
cd Uni_Front && npm test
```

Os testes geram os códigos com o **mesmo `pyotp`** do servidor — não existe
bypass no código de produção.

Verificação manual (roteiro em `Uni_Front/docs/SYSTEM_DESIGN_GUIDE.md` e no
histórico do PR): ativar, sair, entrar só com senha (tem de parar na
verificação), entrar com TOTP, entrar com código de recuperação, repetir o mesmo
código (tem de falhar), regerar, desativar.

---

## Cuidados em produção

* `TOTP_ENCRYPTION_KEY` definida, guardada em cofre e com backup.
* Relógio do servidor sincronizado (UTC).
* Redis disponível: é onde vivem os desafios e o rate limit. Sem cache, a segunda
  etapa não tem onde guardar o desafio.
* Nada de segredo, código ou hash em log, Sentry ou resposta de API — os testes
  cobrem a ausência nos serializers.
