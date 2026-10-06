# Os e-mails do sistema

Esta pasta é gerada — não se edita à mão.

| arquivo | o que é |
|---|---|
| `catalogo-de-emails.xlsx` | A planilha: a **foto** de cada e-mail, o nome, a descrição, como ele é disparado, quem recebe, **se pode ser desligado e por qual permissão passa**, o assunto e a função que o envia. |
| `catalogo-de-emails.csv`  | O mesmo, sem as fotos (abre em qualquer lugar). |
| `catalogo-de-emails.json` | O mesmo, para ler por programa. |
| `html/<chave>.html`       | O e-mail montado com dados de exemplo — o template de verdade. |
| `png/<chave>.png`         | A foto usada na planilha. |

## Para atualizar

```bash
cd backend
python manage.py catalogo_de_emails                    # html + csv + json + xlsx
node scripts/fotos_dos_emails.mjs                      # as fotos (precisa do Playwright)
python manage.py catalogo_de_emails                    # de novo, agora com as fotos na planilha
```

O `.xlsx` exige `openpyxl` (`pip install openpyxl`); sem ele, o comando gera o
resto e avisa. As fotos exigem o Playwright (`npx playwright install chromium`).

## De onde vem o conteúdo

A lista vive em `backend/agenda/catalogo_de_emails.py`. Cada item **renderiza o
e-mail chamando a função que o sistema chama de verdade** — o retrato nunca é
uma cópia velha do template. Nada é enviado: o envio é trocado por uma captura
enquanto o catálogo roda.

`backend/agenda/tests_catalogo_de_emails.py` é a guarda: uma função de envio
nova quebra o teste até alguém escrever o nome do e-mail, o que ele diz e o que
o dispara.

## Quem quer receber o quê

A outra metade da caixa vive em `backend/agenda/preferencias_de_email.py`: o
botão de ligar/desligar de cada e-mail, a permissão que ele exige e os poucos
que saem sempre (convite, redefinição de senha, link de arquivos — com o motivo
escrito). A regra é uma só, e vale para todo e-mail novo:

1. **Nasce ligado** — chega tudo, e quem não quer desliga.
2. **Pode ser desligado** em *Minha conta › Notificações* ou em *Usuários ›
   Editar perfil*; as duas telas mexem na mesma chave.
3. **Sem a permissão, não existe**: a pessoa não vê o botão e não recebe.

As duas telas desenham a lista que o servidor manda, então um e-mail novo
aparece nelas sozinho. `backend/agenda/tests_preferencias_de_email.py` é a
guarda desse lado: e-mail sem botão, botão sem e-mail, tipo sem preferência ou
e-mail que nasça desligado quebram o teste.
