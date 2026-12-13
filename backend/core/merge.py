"""Mesclagem reutilizável de registros duplicados (Passageiros, Agências).
O registro "principal" sobrevive com os valores de campo escolhidos pelo
usuário (campo a campo, de qualquer um dos registros envolvidos); os demais
viram referências apontadas pro principal e em seguida vão pra lixeira
(soft-delete) — nunca são removidos de fato do banco.

Duas portas para o mesmo motor:
  · `merge`  — pela LISTA, mesclando duplicados de verdade (pede editar + excluir);
  · `juntar` — pela FICHA, quando o meu rascunho perdeu a corrida pelo documento
    para quem salvou primeiro (pede só editar; o rascunho sai do banco)."""
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response


class MergeViewSetMixin:
    # Subclasses definem: [(model, fk_field, dedupe_fields_or_None), ...]
    # dedupe_fields evita violar unique_together ao repontar — se já existir
    # uma linha do model pro vencedor com os mesmos dedupe_fields, a linha do
    # perdedor é descartada (CASCADE) em vez de repontada.
    MERGE_RELATED = []
    # Campos com unique=True no model — precisam ser "liberados" no perdedor
    # antes de o vencedor poder herdar o valor.
    MERGE_UNIQUE_FIELDS = []
    MERGE_LABEL = None

    @action(detail=False, methods=['post'])
    def merge(self, request):
        """Mesclar duplicados pela LISTA (barra de seleção). Exige poder editar
        e poder excluir: o usuário escolhe quem sobrevive e manda os outros,
        cadastros de verdade, para a lixeira."""
        return self._executar_merge(
            request,
            winner_id=request.data.get('winner_id'),
            loser_ids=request.data.get('loser_ids') or [],
            fields=request.data.get('fields') or {},
        )

    @action(detail=False, methods=['post'], url_path='juntar')
    def juntar(self, request):
        """JUNTAR O MEU RASCUNHO COM A FICHA QUE JÁ EXISTE.

        QUEM SALVA PRIMEIRO FICA COM A FICHA (Fred, 03/10/2026). Duas pessoas
        podem cadastrar a mesma pessoa/agência ao mesmo tempo sem uma enxergar
        a outra, porque rascunho é privado de quem o começou. Quando a segunda
        clica em Finalizar, a porta do documento único recusa — e manda junto
        o bloco `duplicado` (ver `core/documento_unico.py`), que faz a tela
        abrir o pop-up "este cadastro já existe — juntar os dados?".

        É o mesmo motor do `merge`, com três cercas que o tornam uma operação
        de EDIÇÃO, e não de exclusão:
          · tudo o que entra como perdedor tem de ser RASCUNHO MEU — nunca uma
            ficha de verdade, nunca o rascunho de outra pessoa;
          · o vencedor tem de ser uma ficha que eu ENXERGO (`get_queryset`),
            senão juntar viraria um jeito de escrever na ficha de outra
            agência — e de descobrir o que tem dentro dela;
          · o rascunho some de vez em vez de ir para a lixeira: ele nunca foi
            um cadastro, exatamente como no `discard`.
        Por isso ela pede só a permissão de editar: descartar o próprio
        rascunho já é coisa de quem edita.
        """
        loser_ids = request.data.get('loser_ids') or []
        if not isinstance(loser_ids, list):
            loser_ids = [loser_ids]
        model = self.queryset.model
        try:
            ids = [int(x) for x in loser_ids]
        except (TypeError, ValueError):
            return Response({'error': 'IDs inválidos.'}, status=400)
        rascunhos = list(model.objects.filter(pk__in=ids))
        if len(rascunhos) != len(set(ids)) or not ids:
            return Response({'error': 'Algum registro não foi encontrado.'}, status=404)
        for r in rascunhos:
            if getattr(r, 'status', None) != 'rascunho' or r.created_by_id != request.user.id:
                return Response(
                    {'error': 'Só dá para juntar um rascunho SEU com a ficha que já existe.'},
                    status=403)
        try:
            winner_id = int(request.data.get('winner_id'))
        except (TypeError, ValueError):
            return Response({'error': 'IDs inválidos.'}, status=400)
        if not self.get_queryset().filter(pk=winner_id).exists():
            return Response(
                {'error': 'Este cadastro já existe, mas não está no seu alcance — '
                          'fale com a operadora para juntar os dados.'}, status=403)
        return self._executar_merge(request, winner_id=winner_id, loser_ids=ids,
                                    fields=request.data.get('fields') or {},
                                    apagar_perdedores=True)

    @staticmethod
    def _valor_liberado(model, field, loser):
        """O valor de parking do perdedor: único, e que CABE na coluna.

        A marca leva o valor antigo junto para quem for olhar depois — mas
        `cpf` tem 20 caracteres e `cnpj` tem 20, e "mesclado-7-069.309.480-04"
        tem 25: no Postgres isso é `value too long for type character
        varying(20)` e o merge inteiro morre (no SQLite passava calado, que é
        pior — o dev nunca via). Não cabendo o valor antigo, fica só o `pk`,
        que é o que garante a unicidade; não cabendo nem ele, o `pk` sozinho.
        """
        pk = loser.pk
        antigo = getattr(loser, field) or ''
        limite = getattr(model._meta.get_field(field), 'max_length', None) or 254
        for tentativa in (f'mesclado-{pk}-{antigo}', f'mesclado-{pk}', f'#{pk}', str(pk)):
            if len(tentativa) <= limite:
                return tentativa
        return str(pk)[:limite]

    def _executar_merge(self, request, winner_id, loser_ids, fields, apagar_perdedores=False):
        """O motor, compartilhado pelo `merge` (lista) e pelo `juntar` (rascunho).

        `apagar_perdedores`: o rascunho sai do banco em vez de ir para a
        lixeira — ele nunca foi um cadastro de verdade.
        """
        model = self.queryset.model

        if not winner_id or not loser_ids:
            return Response({'error': 'winner_id e loser_ids são obrigatórios.'}, status=400)
        try:
            winner_id = int(winner_id)
            loser_ids = [int(x) for x in loser_ids]
        except (TypeError, ValueError):
            return Response({'error': 'IDs inválidos.'}, status=400)
        if winner_id in loser_ids:
            return Response({'error': 'O registro principal não pode estar na lista de mesclados.'}, status=400)

        all_ids = [winner_id, *loser_ids]
        records = {r.pk: r for r in model.objects.filter(pk__in=all_ids)}
        if len(records) != len(set(all_ids)):
            return Response({'error': 'Algum registro não foi encontrado.'}, status=404)

        winner = records[winner_id]
        losers = [records[lid] for lid in loser_ids]

        # O nome de cada perdedor para o log — lido ANTES, porque o rascunho
        # pode sair do banco lá dentro e `str(loser)` já não diria nada.
        perdidos = [str(l) for l in losers]

        with transaction.atomic():
            # Lê os valores escolhidos ANTES de qualquer rename abaixo — senão,
            # quando o campo escolhido é único (ex: email) e vem do perdedor,
            # o passo de liberar esse campo no perdedor mudaria o valor em
            # memória antes da gente conseguir copiá-lo pro vencedor.
            field_values = {}
            for field_name, source_id in fields.items():
                source = records.get(int(source_id))
                if source is not None:
                    field_values[field_name] = getattr(source, field_name)

            # Libera campos únicos que o vencedor vai herdar de um perdedor,
            # senão a gravação do vencedor colide com a linha (ainda existente)
            # do próprio perdedor. Vale também para índice CONDICIONAL (o CPF
            # do passageiro, o CNPJ da agência): a condição deles é "vivo e
            # não-rascunho", e o perdedor ainda é as duas coisas quando o
            # vencedor grava — ele só vai para a lixeira no fim.
            for field in self.MERGE_UNIQUE_FIELDS:
                source_id = fields.get(field)
                if source_id is None:
                    continue
                source_id = int(source_id)
                if source_id == winner_id:
                    continue
                for loser in losers:
                    if loser.pk == source_id:
                        setattr(loser, field, self._valor_liberado(model, field, loser))
                        loser.save(update_fields=[field])

            for field_name, value in field_values.items():
                setattr(winner, field_name, value)
            winner.save()

            # Garante que cada valor escolhido campo a campo permaneça EXATAMENTE como
            # selecionado, mesmo quando Model.save() deriva algum deles. Ex.: Passenger.save
            # recalcula full_name a partir de first_name/last_name; se o usuário escolheu o
            # full_name de um perdedor mas manteve o nome do vencedor, o save sobrescreveria
            # a escolha. update() grava direto, sem passar pela derivação do save().
            overrides = {f: v for f, v in field_values.items() if getattr(winner, f) != v}
            if overrides:
                model.objects.filter(pk=winner.pk).update(**overrides)
                for f, v in overrides.items():
                    setattr(winner, f, v)

            for rel_model, fk_field, dedupe_fields in self.MERGE_RELATED:
                qs = rel_model.objects.filter(**{f'{fk_field}__in': losers})
                if dedupe_fields:
                    for obj in list(qs):
                        dup_filter = {fk_field: winner, **{f: getattr(obj, f) for f in dedupe_fields}}
                        if rel_model.objects.filter(**dup_filter).exists():
                            obj.delete()
                        else:
                            setattr(obj, fk_field, winner)
                            obj.save(update_fields=[fk_field])
                else:
                    qs.update(**{fk_field: winner})

            for loser in losers:
                if apagar_perdedores:
                    loser.delete()   # rascunho: nunca foi real (mesma regra do `discard`)
                    continue
                loser.is_deleted = True
                loser.deleted_at = timezone.now()
                loser.save(update_fields=['is_deleted', 'deleted_at'])

        from audit.models import AuditLog
        from audit.tracking import user_display
        from audit.middleware import get_current_ip
        AuditLog.objects.create(
            user=request.user, user_display=user_display(request.user), action='merge',
            model_name=model.__name__, model_label=self.MERGE_LABEL or model.__name__,
            object_id=str(winner.pk),
            object_repr=(f'Juntado ao rascunho: {winner} ← {", ".join(perdidos)}'
                         if apagar_perdedores else
                         f'Mesclado: {winner} ← {", ".join(perdidos)}'),
            ip_address=get_current_ip(),
        )

        return Response(self.get_serializer(winner).data)
