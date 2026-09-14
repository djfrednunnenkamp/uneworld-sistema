#!/bin/sh
set -e

if [ "$DB_ENGINE" = "postgresql" ]; then
  echo "Aguardando o banco de dados em ${DB_HOST:-db}:${DB_PORT:-5432}..."
  until python -c "
import socket, os, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(1)
try:
    s.connect((os.environ.get('DB_HOST', 'db'), int(os.environ.get('DB_PORT', 5432))))
except OSError:
    sys.exit(1)
"; do
    sleep 1
  done
  echo "Banco de dados disponível."
fi

python manage.py migrate --noinput
python manage.py collectstatic --noinput

# O CATÁLOGO DE LUGARES SE ENCHE SOZINHO — em segundo plano, e sem poder
# derrubar nada.
#
# Encher o catálogo (as cidades que faltam, as do mundo inteiro, os outros nomes
# de cada lugar) era trabalho de botão na tela de Configurações. Botão de uso
# único obriga alguém a lembrar de apertá-lo no servidor novo, e fica ali para
# sempre convidando a ser apertado de novo; ele saiu, e este comando ficou no
# lugar dele.
#
# Três cuidados, e os três são o motivo de ele estar AQUI e não numa migração:
#
#   1. `&` — roda em segundo plano. A etapa do planeta leva horas; dentro do
#      `migrate` ela deixaria o sistema fora do ar todo esse tempo.
#   2. `|| true` — erro dele não é erro da subida. Sem internet, com o GeoNames
#      fora do ar ou com o download pela metade, o sistema sobe igual e a etapa
#      tenta de novo na próxima subida.
#   3. cada etapa pergunta ao banco se ainda é necessária, então subir o
#      container dez vezes não refaz o trabalho nem multiplica cidade.
#
# PREPARAR_CATALOGO=0 desliga; PREPARAR_CATALOGO_SEM_PLANETA=1 mantém as etapas
# rápidas e pula só a das cidades do mundo inteiro.
if [ "${PREPARAR_CATALOGO:-1}" = "1" ]; then
  echo "Preparando o catálogo de lugares em segundo plano (não bloqueia a subida)..."
  (python manage.py preparar_catalogo_de_lugares || echo "preparo do catálogo falhou — o sistema segue de pé") &
fi

echo "Iniciando Daphne (ASGI) na porta 8000..."
RUN_SCHEDULER=1 exec daphne -b 0.0.0.0 -p 8000 core.asgi:application
