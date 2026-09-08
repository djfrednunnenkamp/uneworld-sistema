/* AS FOTOS DOS E-MAILS — uma imagem de cada template, para a planilha.
 *
 *   node scripts/fotos_dos_emails.mjs [pasta]     (padrão: ../docs/emails)
 *
 * Lê os `html/<chave>.html` que o `manage.py catalogo_de_emails` escreve e salva
 * `png/<chave>.png`. Roda com o Playwright: `npx playwright install chromium`
 * na primeira vez.
 *
 * A largura é a de um cliente de e-mail (680px) e a captura é da página inteira
 * — o e-mail tem de aparecer como quem recebe o vê, não cortado na dobra.
 */
/* O Playwright pode estar instalado no projeto (npm i -D playwright) ou só no
   cache do npx — aceita os dois, para o script rodar sem instalar nada de novo. */
const { chromium } = await import('playwright')
  .catch(() => import(process.env.PLAYWRIGHT_PATH || 'playwright'))
import { readdirSync, mkdirSync } from 'node:fs'
import { join, resolve, basename } from 'node:path'

const base = resolve(process.argv[2] || join(import.meta.dirname, '..', '..', 'docs', 'emails'))
const entrada = join(base, 'html')
const saida = join(base, 'png')
mkdirSync(saida, { recursive: true })

const navegador = await chromium.launch()
const pagina = await (await navegador.newContext({ viewport: { width: 680, height: 900 }, deviceScaleFactor: 2 })).newPage()
for (const arquivo of readdirSync(entrada).filter(f => f.endsWith('.html'))) {
  const chave = basename(arquivo, '.html')
  await pagina.goto('file://' + join(entrada, arquivo), { waitUntil: 'networkidle' })
  await pagina.screenshot({ path: join(saida, `${chave}.png`), fullPage: true })
  console.log('foto:', chave)
}
await navegador.close()
