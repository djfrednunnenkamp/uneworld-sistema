"""TODO CAMPO DE ARQUIVO TEM DONO — ou uma validação, ou uma razão para não ter.

O buraco que este teste fecha é silencioso: alguém acrescenta um `FileField` num
modelo novo, o serializer aceita o campo, e o sistema passa a guardar qualquer
arquivo de qualquer tamanho — em vários casos no storage PÚBLICO, servido pelo
nosso domínio. Um `.html` ali é uma página executável com o nosso endereço; uma
foto de celular sem tratamento entrega o GPS de quem a tirou.

Não dá para adivinhar qual validador cada campo quer, então a regra é a mesma da
auditoria: o campo aparece aqui, declarado. Ou tem validação, ou tem motivo.
"""
from django.apps import apps
from django.db import models
from django.test import TestCase

#: Campos que NÃO precisam de validação de upload, com o porquê. Só entram aqui
#: os que o SISTEMA escreve — nunca os que chegam de um formulário.
SEM_VALIDACAO = {
    # O sistema copia um arquivo que JÁ passou pela validação na porta dele.
    'audit.AuditActorAvatar.image': 'cópia congelada do avatar, já validado no upload original',
    'drive.DriveNode.thumb': 'miniatura gerada pelo servidor a partir do arquivo já gravado',
    'drive.DriveNodeVersion.file': 'versão anterior do arquivo do Drive, gravada pelo servidor',
    'drive.DriveNodeVersion.changes_file': 'diff do OnlyOffice, escrito pelo callback do editor',
    # O Drive é o arquivo PESSOAL de cada um: aceitar qualquer arquivo é o
    # recurso, não um descuido. O que o protege é do outro lado — na ENTREGA, o
    # Content-Type sai dos bytes reais por allowlist e tudo que não está nela vai
    # como anexo, com `nosniff` (ver drive/views.py::preview) — mais a cota de
    # espaço por usuário. O front recusa o perigoso antes de subir.
    'drive.DriveNode.file': 'arquivo pessoal; protegido na entrega (allowlist de '
                            'Content-Type + nosniff) e pela cota, não na entrada',
    # Porta pública do site: validação própria em curriculos/serializers.py
    # (tipo pelos BYTES — só PDF/DOC/DOCX — e teto de 5 MB), storage privado e
    # entrega só como anexo com `nosniff`. Os validadores genéricos aceitariam
    # imagem, que currículo não é.
    'curriculos.Curriculo.arquivo': 'validado por assinatura (PDF/DOC/DOCX) e tamanho '
                                    'em curriculos/serializers.py; entregue só como anexo',
}

#: Os validadores que contam como "este campo está protegido".
VALIDADORES = (
    'validate_document_file', 'validate_video_file', 'validate_media_file',
    'validate_attachment_file', 'validate_any_upload_file', 'sanitize_image',
    'process_image', '_imagem_conferida',
)


def _fontes_do_app(rotulo):
    """Todo o código do app num texto só — é onde a validação estaria."""
    import pathlib
    cfg = apps.get_app_config(rotulo)
    raiz = pathlib.Path(cfg.path)
    texto = []
    for py in raiz.glob('*.py'):
        if py.name.startswith('tests'):
            continue
        texto.append(py.read_text(encoding='utf-8'))
    return '\n'.join(texto)


class CoberturaDeUploadsTest(TestCase):
    def test_todo_campo_de_arquivo_tem_validacao_ou_motivo(self):
        pendentes = []
        for modelo in apps.get_models():
            rotulo = modelo._meta.app_label
            if rotulo in ('admin', 'auth', 'contenttypes', 'sessions'):
                continue
            campos = [f for f in modelo._meta.get_fields()
                      if isinstance(f, (models.FileField, models.ImageField))]
            if not campos:
                continue
            fonte = _fontes_do_app(rotulo)
            protegido = any(v in fonte for v in VALIDADORES)
            for f in campos:
                chave = f'{rotulo}.{modelo.__name__}.{f.name}'
                if chave in SEM_VALIDACAO or protegido:
                    continue
                pendentes.append(chave)
        self.assertEqual(
            pendentes, [],
            'Campo de arquivo sem validação de upload. Valide com um dos '
            f'{VALIDADORES} no serializer/view do app, ou declare o motivo em '
            'core/tests_uploads_cobertura.py::SEM_VALIDACAO.\nPendentes: '
            + ', '.join(pendentes),
        )

    def test_os_motivos_declarados_ainda_existem(self):
        """Campo que sumiu do modelo não pode continuar dispensado aqui — a lista
        envelheceria virando uma lista de desculpas para campos inexistentes."""
        vivos = set()
        for modelo in apps.get_models():
            for f in modelo._meta.get_fields():
                if isinstance(f, (models.FileField, models.ImageField)):
                    vivos.add(f'{modelo._meta.app_label}.{modelo.__name__}.{f.name}')
        mortos = sorted(set(SEM_VALIDACAO) - vivos)
        self.assertEqual(mortos, [], f'Campos declarados que não existem mais: {mortos}')
