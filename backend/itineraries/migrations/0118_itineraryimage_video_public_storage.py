# Generated manually (mesmo padrão de 0080_alter_itineraryimage_image.py) em
# 2026-08-29 — video_normalized/video_normalized_webm/thumbnail passam a usar
# o storage público (S3), igual ao campo `image`. Sem impacto no schema do
# banco (storage é só metadado do Django, não vira coluna/ALTER TABLE).

import core.storages
import itineraries.models
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('itineraries', '0117_itinerary_map_close_route'),
    ]

    operations = [
        migrations.AlterField(
            model_name='itineraryimage',
            name='video_normalized',
            field=models.FileField(blank=True, null=True, storage=core.storages.public_media_storage, upload_to=itineraries.models.secure_itinerary_video_norm_path, verbose_name='Vídeo normalizado (MP4/H.264)'),
        ),
        migrations.AlterField(
            model_name='itineraryimage',
            name='video_normalized_webm',
            field=models.FileField(blank=True, null=True, storage=core.storages.public_media_storage, upload_to=itineraries.models.secure_itinerary_video_webm_path, verbose_name='Vídeo normalizado (WebM/VP9)'),
        ),
        migrations.AlterField(
            model_name='itineraryimage',
            name='thumbnail',
            field=models.FileField(blank=True, null=True, storage=core.storages.public_media_storage, upload_to=itineraries.models.secure_itinerary_thumb_path, verbose_name='Miniatura do vídeo'),
        ),
    ]
