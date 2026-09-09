"""Guarda: no roteiro, campo de data opcional aceita vazio.

O pop-up "Adicionar hotel" mandava `check_in: ''` (roteiro ainda sem data de
início, nada a chutar) e o DRF derrubava a criação inteira com "Formato de data
inválido" — na tela, um seco "Erro ao adicionar hotel". Navio e trem escapavam
só porque o pop-up deles não manda data nenhuma; a mesma requisição, com o
campo vazio, quebrava igual.

Por isso o teste não olha o hotel: varre TODO serializer do roteiro. Um
serializer novo (o próximo transporte, a próxima reserva) com data opcional que
esqueça o `DatasVaziasSaoNulas` faz este teste falhar antes de chegar na tela.
"""
import inspect

from django.test import TestCase
from rest_framework import serializers as drf

from itineraries import serializers as mod


def _campos_de_data_opcionais():
    """(rótulo, campo) de toda data/data-hora gravável e nula do roteiro."""
    for nome, obj in vars(mod).items():
        if not (inspect.isclass(obj) and issubclass(obj, drf.ModelSerializer)):
            continue
        if getattr(getattr(obj, 'Meta', None), 'model', None) is None:
            continue
        for campo, f in obj().fields.items():
            if f.read_only or not isinstance(f, (drf.DateField, drf.DateTimeField)):
                continue
            if f.allow_null:
                yield f'{nome}.{campo}', f


class DataVaziaTest(TestCase):
    def test_data_opcional_do_roteiro_aceita_vazio(self):
        problemas = []
        for rotulo, f in _campos_de_data_opcionais():
            try:
                if f.run_validation('') is not None:
                    problemas.append(f'{rotulo}: vazio não virou None')
            except drf.ValidationError as e:
                problemas.append(f'{rotulo}: {e.detail}')
        self.assertEqual(problemas, [], 'Falta `DatasVaziasSaoNulas` (core.serializers) em: '
                                       + '; '.join(problemas))

    def test_data_escrita_errada_continua_recusada(self):
        """Tolerar o vazio não é tolerar qualquer coisa."""
        s = mod.ItineraryHotelSerializer(data={'itinerary': 1, 'name': 'X', 'check_in': 'ontem'})
        self.assertFalse(s.is_valid())
        self.assertIn('check_in', s.errors)
