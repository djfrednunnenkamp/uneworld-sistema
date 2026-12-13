FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libgomp1 libglib2.0-0 \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*
# ffmpeg + ffprobe: normalização de vídeo da Galeria (H.264/faststart/timestamps)
# e geração de thumbnails. Ver itineraries/services/video.py e settings FFMPEG_BIN.

COPY requirements.txt .
# pillow-heif (HEIC/HEIF do pipeline central de imagem) instala por WHEEL manylinux
# com a libheif embutida — NÃO precisa de pacote apt. AVIF já vem no próprio Pillow.
# Se algum dia o `manage.py check` reclamar de core.images.W001/W002, o problema é
# a versão da wheel/Pillow, não falta de biblioteca do sistema.
RUN apt-get update && apt-get install -y --no-install-recommends gcc libpq-dev \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y gcc libpq-dev \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# A-15: roda como usuário NÃO-root. Cria appuser, garante que os diretórios que
# o entrypoint escreve (staticfiles/media do collectstatic, sqlite em dev) sejam
# dele, e torna o entrypoint executável ANTES de trocar de usuário.
#
# `.cache-miniaturas` entra aqui porque é escrito em tempo de execução: são as
# cópias locais das miniaturas (core/thumbs.py), que existem para não buscar
# no bucket — que fica em Ohio, três vezes mais longe do que este servidor.
# Ele se perde a cada deploy, e tudo bem: é um cache, e se refaz sozinho na
# primeira visita. Montá-lo num volume o faria sobreviver, se um dia valer.
RUN chmod +x entrypoint.sh \
    && adduser --disabled-password --gecos '' appuser \
    && mkdir -p /app/staticfiles /app/media /app/.cache-miniaturas \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

ENTRYPOINT ["./entrypoint.sh"]
