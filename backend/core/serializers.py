"""DATA VAZIA É DATA VAZIA — e não "formato inválido".

O front manda o que o formulário tem. Campo de data que ninguém preencheu vale
`''` em HTML, e é isso que sai no JSON quando o roteiro ainda não tem data de
início: o pop-up "Adicionar hotel" chuta o check-in a partir do começo da
viagem, não havia começo, e o hotel ia com `check_in: ''`. O DRF então recusava
a criação inteira com "Formato de data inválido. Use um dos formatos a seguir:
YYYY-MM-DD." — e o usuário via só "Erro ao adicionar hotel", sem nenhuma pista
de que o problema era a data que ele nem tinha digitado.

Para o banco, `''` e `null` dizem a MESMA coisa nesses campos: não tem data.
Quem é `null=True` no model aceita não ter data; recusar o `''` é recusar a
única forma que um formulário tem de dizer "vazio".

A regra mora aqui, e não copiada em cada serializer:
  - campo de data/data-hora que aceita nulo → `''` (ou só espaços) vira `None`;
  - campo obrigatório → nada muda, continua recusando o vazio como sempre.

Aplique o mixin no serializer (`class X(DatasVaziasSaoNulas, ModelSerializer)`).
`itineraries.tests_data_vazia` é a guarda: um serializer novo do roteiro com
data opcional que esqueça o mixin faz o teste falhar.
"""
from django.db import models as djm
from rest_framework import serializers


class DataOuVazio(serializers.DateField):
    """DateField que lê `''` como "sem data" quando o campo aceita nulo."""

    def to_internal_value(self, value):
        if self.allow_null and isinstance(value, str) and not value.strip():
            return None
        return super().to_internal_value(value)


class DataHoraOuVazio(serializers.DateTimeField):
    """O mesmo, para data-hora."""

    def to_internal_value(self, value):
        if self.allow_null and isinstance(value, str) and not value.strip():
            return None
        return super().to_internal_value(value)


class DatasVaziasSaoNulas:
    """Troca os campos de data montados a partir do model pelos tolerantes.

    Só troca os que o model deixa nulos — o campo obrigatório continua exigindo
    uma data de verdade. (Em Django, `DateTimeField` herda de `DateField`, por
    isso a data-hora é testada primeiro.)
    """

    def build_standard_field(self, field_name, model_field):
        classe, kwargs = super().build_standard_field(field_name, model_field)
        if model_field.null:
            if isinstance(model_field, djm.DateTimeField):
                classe = DataHoraOuVazio
            elif isinstance(model_field, djm.DateField):
                classe = DataOuVazio
        return classe, kwargs
