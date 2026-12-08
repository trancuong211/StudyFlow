from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ai_assistant', '0010_chatmessage_metadata'),
    ]

    operations = [
        migrations.AddField(
            model_name='chatmessage',
            name='apply_status',
            field=models.CharField(
                choices=[
                    ('pending', 'Chưa áp dụng'),
                    ('applying', 'Đang áp dụng'),
                    ('applied', 'Đã áp dụng'),
                ],
                db_index=True,
                default='pending',
                max_length=10,
            ),
        ),
    ]
