"""Conserta os pontos do mapa que nasceram na coordenada (0, 0).

A tela mandava `latitude: 0, longitude: 0` quando a cidade escolhida nos
Destinos ainda não tinha coordenada no catálogo (`Number(null)` é 0 no
navegador). O servidor aceitava, e o pino ia parar na "Null Island" — um pedaço
de Atlântico no golfo da Guiné. A causa foi corrigida nos dois lados; este
comando arruma o que já estava gravado.

Para cada ponto em (0, 0) ele procura a cidade pelo TÍTULO do ponto (que é o
nome da cidade, porque foi assim que ele nasceu) DENTRO DOS DESTINOS DAQUELE
ROTEIRO — e só aí, se não achar, no catálogo inteiro, preferindo os países do
roteiro. O nome sozinho não serve: há uma Toronto na Austrália e uma Kingston na
ilha de Norfolk, e o conserto mandaria o pino para o outro lado do mundo. A
coordenada vem do catálogo (buscando fora só se ele ainda não souber, e
guardando a resposta lá, para todo mundo).

    python manage.py corrigir_pontos_no_zero            # mostra o que faria
    python manage.py corrigir_pontos_no_zero --aplicar  # grava
"""
import time

from django.core.management.base import BaseCommand

from config_api.models import ConfigCity
from config_api.textsearch import normalize_text
from core.geocodificacao import coordenada_da_cidade
from itineraries.models import ItineraryMapPoint


class Command(BaseCommand):
    help = 'Corrige pontos do mapa gravados na coordenada (0, 0).'

    def add_arguments(self, parser):
        parser.add_argument('--aplicar', action='store_true',
                            help='Grava as correções (sem isto, só mostra).')

    @staticmethod
    def _paises_provaveis(roteiro, titulos):
        """Em que país este roteiro se passa.

        Os destinos do roteiro respondem na hora — quando estão gravados. Mas o
        ponto do mapa é criado NA HORA (ação imediata) e a lista de cidades só
        vai ao banco no "Salvar": um roteiro montado e não salvo tem os pinos e
        nenhuma cidade. Aí quem responde são os PRÓPRIOS pontos: entre os
        títulos, os que existem em um país só (Gananoque, no Canadá) dizem onde
        a viagem acontece, e é isso que desempata os que existem em vários
        (Toronto está no Canadá, na Austrália e nos Estados Unidos).
        """
        paises = set(roteiro.countries.values_list('id', flat=True))
        if paises:
            return paises
        for t in titulos:
            # DISTINCT antes de cortar: sem isso, um nome que se repete em vinte
            # cidades do mesmo país (Kingston, na Austrália) parecia "só um país"
            # nas primeiras linhas e entrava como se fosse o país da viagem.
            achadas = list(ConfigCity.objects.filter(name_ascii=normalize_text(t))
                           .values_list('state__country_id', flat=True).distinct()[:3])
            if len(achadas) == 1 and achadas[0]:
                paises.add(achadas[0])
        return paises

    @staticmethod
    def _cidade_do_ponto(nome, roteiro, paises):
        """A cidade que deu origem ao ponto: primeiro entre os DESTINOS do
        roteiro (é de lá que ele nasceu), depois no catálogo, dentro dos países
        prováveis. Sem nada disso, devolve None — pino errado é pior do que pino
        ausente, porque ninguém desconfia dele."""
        if not nome:
            return None
        chave = normalize_text(nome)
        doRoteiro = roteiro.cities.select_related('state__country').filter(name_ascii=chave).first()
        if doRoteiro is not None:
            return doRoteiro
        if not paises:
            return None
        candidatas = list(ConfigCity.objects.select_related('state__country')
                          .filter(name_ascii=chave, state__country_id__in=paises)[:2])
        # Duas cidades do mesmo nome no mesmo país não dá para desempatar sozinho.
        return candidatas[0] if len(candidatas) == 1 else None

    def handle(self, *args, **opts):
        aplicar = opts['aplicar']
        pontos = list(ItineraryMapPoint.objects.filter(latitude=0, longitude=0)
                      .select_related('itinerary'))
        if not pontos:
            self.stdout.write(self.style.SUCCESS('Nenhum ponto em (0, 0) — nada a fazer.'))
            return

        # Os países prováveis são por ROTEIRO (os pontos dele se explicam entre si).
        porRoteiro = {}
        for pt in pontos:
            porRoteiro.setdefault(pt.itinerary_id, []).append((pt.title or '').strip())
        paisesDoRoteiro = {}

        corrigidos, sem_lugar = 0, []
        for pt in pontos:
            nome = (pt.title or '').strip()
            if pt.itinerary_id not in paisesDoRoteiro:
                paisesDoRoteiro[pt.itinerary_id] = self._paises_provaveis(
                    pt.itinerary, porRoteiro[pt.itinerary_id])
            cidade = self._cidade_do_ponto(nome, pt.itinerary, paisesDoRoteiro[pt.itinerary_id])
            precisaBuscarFora = cidade is not None and cidade.latitude is None
            lat, lng = coordenada_da_cidade(cidade)
            # O serviço de busca aceita cerca de UMA consulta por segundo: sem o
            # respiro, a segunda cidade em diante volta vazia e o ponto ficaria
            # "sem lugar" por pressa nossa, não por não existir.
            if precisaBuscarFora:
                time.sleep(1.2)
            onde = f'#{pt.id} "{nome or "(sem título)"}" (roteiro {pt.itinerary_id})'
            if lat is None:
                sem_lugar.append(onde)
                continue
            self.stdout.write(f'{onde} → {lat:.5f}, {lng:.5f}')
            if aplicar:
                pt.latitude, pt.longitude = lat, lng
                pt.save(update_fields=['latitude', 'longitude'])
            corrigidos += 1

        if sem_lugar:
            self.stdout.write(self.style.WARNING(
                f'{len(sem_lugar)} ponto(s) sem cidade correspondente — marque à mão no mapa:'))
            for o in sem_lugar:
                self.stdout.write(f'  {o}')
        fim = f'{corrigidos} ponto(s) {"corrigidos" if aplicar else "a corrigir"}.'
        self.stdout.write(self.style.SUCCESS(fim) if aplicar else self.style.NOTICE(
            fim + ' Rode de novo com --aplicar para gravar.'))
