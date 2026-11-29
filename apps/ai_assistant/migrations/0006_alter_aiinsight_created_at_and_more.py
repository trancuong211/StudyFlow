from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_assistant', '0005_aiconfiguration_base_url_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='aiinsight',
            name='created_at',
            field=models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Thời điểm tạo'),
        ),
        migrations.AddIndex(
            model_name='aiinsight',
            index=models.Index(fields=['user', 'insight_type', 'is_dismissed', '-created_at'], name='aiinsight_cache_lookup_idx'),
        ),
    ]
