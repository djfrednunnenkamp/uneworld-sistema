"""As preferências de e-mail viram UMA lista: a do que a pessoa desligou.

`db_default=[]` porque a coluna nasce NOT NULL e o servidor antigo continua
gravando preferências enquanto a migração sobe — sem ele, todo INSERT de código
velho estoura até o deploy terminar.

Nada é copiado dos campos antigos de propósito. Eles eram opt-in (nasciam
desligados), então "False" ali não quer dizer "não quero": quer dizer "nunca
mexi nisso". Converter aquilo em recusa calaria o sistema para quase todo mundo.
A caixa nova começa vazia, que é como se diz "ligado em tudo".
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agenda', '0033_calendarpreference_list_rows_per_page'),
    ]

    operations = [
        migrations.AddField(
            model_name='calendarpreference',
            name='emails_desligados',
            field=models.JSONField(blank=True, db_default=[], default=list, verbose_name='E-mails que o usuário desligou'),
        ),
        migrations.AlterField(
            model_name='calendarpreference',
            name='digest_enabled',
            field=models.BooleanField(default=False, verbose_name='Resumo automático por e-mail (legado)'),
        ),
        migrations.AlterField(
            model_name='calendarpreference',
            name='receive_birthday_emails',
            field=models.BooleanField(default=False, verbose_name='Receber e-mails de aniversários de passageiros (legado)'),
        ),
        migrations.AlterField(
            model_name='calendarpreference',
            name='receive_deadline_emails',
            field=models.BooleanField(default=False, verbose_name='Receber e-mails de prazos de confirmação (legado)'),
        ),
        migrations.AlterField(
            model_name='calendarpreference',
            name='receive_task_emails',
            field=models.BooleanField(default=False, verbose_name='Receber e-mails de pendências (legado)'),
        ),
        migrations.AlterField(
            model_name='calendarpreference',
            name='reminder_enabled',
            field=models.BooleanField(default=False, verbose_name='Lembrete de prazos por e-mail (legado)'),
        ),
        migrations.AlterField(
            model_name='emaillog',
            name='email_type',
            field=models.CharField(choices=[('daily_digest', 'Digest diário'), ('digest', 'Resumo do calendário'), ('deadline', 'Prazo de confirmação'), ('task', 'Pendência'), ('birthday', 'Aniversário de passageiro'), ('reservation', 'Reserva de assentos'), ('reminder', 'Lembrete de prazos'), ('reset_password', 'Redefinição de senha'), ('invite', 'Convite'), ('public_link', 'Link de arquivos'), ('other', 'Outro')], default='other', max_length=30, verbose_name='Tipo'),
        ),
    ]
