"""A NACIONALIDADE DEIXA DE NASCER PREENCHIDA.

Pedido do Fred (24/09/2026): "o Brasil não pode vir pré-preenchido como
nacionalidade". O campo tinha `default='BRASILEIRA'`, então todo passageiro
criado sem passar pelo campo — importação de planilha, cadastro rápido, link do
passageiro — nascia brasileiro. Num campo de IDENTIDADE, preenchido sozinho é
pior do que vazio: vazio a tela cobra (é obrigatório e tem estrela); preenchido
por ninguém passa por conferido, e é assim que sai no bilhete.

O QUE JÁ ESTÁ GRAVADO NÃO É MEXIDO. Tirar o padrão vale para quem nasce daqui
para a frente; apagar a nacionalidade de quem já tem seria jogar fora também o
que veio de planilha de verdade, e não há como distinguir uma coisa da outra
olhando só a coluna. Quem quiser limpar os antigos tem o comando
`limpar_nacionalidade_automatica` (com `--conferir` antes de mexer).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('passengers', '0034_alter_documentuploadstaging_unique_together_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='passenger',
            name='nationality',
            field=models.CharField(blank=True, max_length=100, verbose_name='Nacionalidade principal'),
        ),
    ]
