"""Carga inicial das FOTOS DE CAPA: as 13 que o site já mostrava.

Pedido do Fred (04/10): "Aqui ele tem que já importar as fotos que tem lá no
site, pra eu poder editar ou tirar elas." A aba Site › Listas do site › Fotos de
capa nascia vazia, e o `uneworld-lp` usava o catálogo embutido nele
(`lib/hero-fotos.ts`). Este comando copia aquele catálogo — os mesmos arquivos,
na mesma ordem, com o mesmo enquadramento — para a lista da intranet.

Uso (o `entrypoint.sh` já chama a cada subida; rodar à mão é só para conferir):
    python manage.py semear_fotos_de_capa

POR QUE COMANDO E NÃO MIGRAÇÃO (parceiros e mídia foram por migração, a 0004)

Aquelas duas listas são só linha no banco. Esta grava ARQUIVO no storage
público (S3 em produção), e isso não cabe numa migração:

  1. Migração roda uma vez e fica anotada como feita. Se o S3 estivesse fora do
     ar naquele deploy, ou ela estourava — e migração que estoura derruba o
     container (`set -e` no entrypoint; guia, "NENHUMA MIGRAÇÃO PODE DERRUBAR O
     SERVIDOR") — ou engolia o erro e nunca mais tentava. O comando falha sem
     derrubar nada e tenta de novo na subida seguinte.
  2. Migração roda na criação de TODO banco de teste, antes de qualquer
     `override_settings`: cada `manage.py test`, de qualquer app, gravaria 13
     arquivos na mídia de verdade (ou no bucket de quem tem S3 no `.env`).
  3. É o que o projeto já faz com trabalho de deploy que depende de rede: ver
     `preparar_catalogo_de_lugares` no entrypoint.

AS REGRAS

  · Só semeia se NUNCA existiu foto de capa — a conta inclui as que estão na
    lixeira. Quem já cadastrou ou apagou alguma coisa não é atropelado, e rodar
    de novo não duplica nem ressuscita.
  · Tudo ou nada. Primeiro sobem os 13 arquivos; só com todos no storage as 13
    linhas entram no banco, numa transação. Se qualquer passo falhar, os
    arquivos que já subiram são apagados e nenhuma linha fica: a lista continua
    vazia, o site continua no catálogo embutido, e a próxima subida recomeça do
    zero. Metade da lista seria pior que nenhuma — com UMA foto cadastrada o
    site larga o catálogo embutido e passa a rodar só o que veio da intranet.
  · Os arquivos entram como estão (`seed/hero/*.webp`, já otimizados para o
    site): não passam pelo pipeline de imagem, que os recomprimiria.
  · O nome no storage é o do upload normal (`sitecontent/hero/<uuid>.webp`).
"""
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from sitecontent.models import SiteHeroPhoto, secure_hero_photo_path

PASTA = Path(__file__).resolve().parents[2] / 'seed' / 'hero'

# (arquivo, descrição interna, focus_x, focus_y) — na ordem do site.
#
# O site tinha DOIS enquadramentos por foto e a intranet tem UM ponto focal:
#   focus_y = o Y de `HERO_FOTO_POSICAO` (faixa de banner no desktop);
#   focus_x = o X de `HERO_FOTO_POSICAO_MOVEL` (tela estreita).
# No desktop o banner não corta a foto na horizontal, então o X só pesa no
# celular — e os dois catálogos já concordavam no Y de todas as fotos.
FOTOS = [
    ('hero-santorini.webp', 'Santorini', 70, 55),
    ('hero-machu-picchu.webp', 'Machu Picchu', 55, 62),
    ('hero-roma.webp', 'Roma', 70, 52),
    ('hero-sydney.webp', 'Sydney', 55, 55),
    ('hero-tailandia.webp', 'Tailândia', 50, 50),
    ('hero-egito.webp', 'Egito', 60, 48),
    ('hero-istambul.webp', 'Istambul', 68, 45),
    ('hero-japao.webp', 'Japão', 55, 42),
    ('hero-paris.webp', 'Paris', 62, 45),
    ('hero-safari-africa.webp', 'Safári na África', 55, 55),
    ('hero-patagonia.webp', 'Patagônia', 50, 45),
    ('hero-india.webp', 'Índia', 50, 50),
    ('hero-sydney-porto.webp', 'Porto de Sydney', 60, 50),
]


class Command(BaseCommand):
    help = 'Semeia as fotos de capa com as 13 do catálogo embutido do site (só se a lista nunca teve foto).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--ignorar-lixeira', action='store_true',
            help='Semeia mesmo com fotos na lixeira, desde que não haja nenhuma foto no ar.',
        )

    def _ja_tem(self, ignorar_lixeira):
        """A lista já foi usada?

        O manager padrão não esconde a lixeira: foto excluída também conta, e é
        isso que impede a carga de voltar sozinha depois de alguém apagar as 13
        de propósito.

        `--ignorar-lixeira` existe para UM caso, que aconteceu em produção em
        04/10/2026: antes de a carga existir, o Frederico cadastrou uma foto de
        teste e a apagou — e no mesmo minuto pediu que as fotos do site viessem
        para cá. A lista estava vazia, mas "já teve foto", e a carga do deploy
        se recusou. O entrypoint NUNCA passa a opção: ela é para rodar à mão,
        uma vez, com o pedido em mãos.
        """
        fotos = SiteHeroPhoto.objects.all()
        if ignorar_lixeira:
            fotos = fotos.filter(is_deleted=False)
        return fotos.exists()

    def handle(self, *args, **options):
        ignorar_lixeira = options.get('ignorar_lixeira', False)
        if self._ja_tem(ignorar_lixeira):
            self.stdout.write('Fotos de capa: a lista já tem (ou já teve) fotos — nada a semear.')
            return

        faltando = [arquivo for arquivo, *_ in FOTOS if not (PASTA / arquivo).is_file()]
        if faltando:
            raise CommandError(f'Fotos de capa: arquivos ausentes em {PASTA}: {", ".join(faltando)}')

        storage = SiteHeroPhoto._meta.get_field('image').storage
        gravados = []
        try:
            for arquivo, _titulo, _x, _y in FOTOS:
                with open(PASTA / arquivo, 'rb') as f:
                    gravados.append(storage.save(secure_hero_photo_path(None, arquivo), File(f)))

            with transaction.atomic():
                # Confere de novo, agora colado no INSERT: se alguém cadastrou
                # uma foto enquanto os arquivos subiam, esta carga desiste.
                if self._ja_tem(ignorar_lixeira):
                    raise _ListaJaPreenchida()
                SiteHeroPhoto.objects.bulk_create([
                    SiteHeroPhoto(title=titulo, image=nome, focus_x=x, focus_y=y,
                                  pages=[], order=i, is_active=True)
                    for i, ((_arquivo, titulo, x, y), nome) in enumerate(zip(FOTOS, gravados))
                ])
        except _ListaJaPreenchida:
            self._apagar(storage, gravados)
            self.stdout.write('Fotos de capa: a lista foi preenchida enquanto a carga rodava — nada a semear.')
            return
        except Exception as erro:
            self._apagar(storage, gravados)
            raise CommandError(
                f'Fotos de capa: a carga falhou e nada foi gravado ({type(erro).__name__}: {erro}). '
                'A lista segue vazia e o site segue no catálogo embutido; a próxima subida tenta de novo '
                '(ou rode `python manage.py semear_fotos_de_capa`).'
            ) from erro

        self.stdout.write(self.style.SUCCESS(f'Fotos de capa: {len(gravados)} fotos semeadas.'))

    def _apagar(self, storage, nomes):
        """Desfaz os envios. Falha aqui não muda o desfecho (nenhuma linha
        aponta para estes arquivos) — só deixa lixo no storage, e é anotada."""
        for nome in nomes:
            try:
                storage.delete(nome)
            except Exception as erro:  # noqa: BLE001
                self.stderr.write(f'Fotos de capa: não consegui apagar {nome} do storage ({erro}).')


class _ListaJaPreenchida(Exception):
    pass
