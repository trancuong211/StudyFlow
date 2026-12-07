from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0003_alter_user_daily_study_goal_hours_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='EmailVerification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(db_index=True, max_length=254, verbose_name='Email')),
                ('code_hash', models.CharField(max_length=128, verbose_name='Mã xác nhận (đã hash)')),
                ('pending_data', models.JSONField(default=dict, verbose_name='Dữ liệu đăng ký tạm')),
                ('attempts', models.PositiveSmallIntegerField(default=0, verbose_name='Số lần nhập sai')),
                ('last_sent_at', models.DateTimeField(verbose_name='Lần gửi gần nhất')),
                ('expires_at', models.DateTimeField(verbose_name='Hết hạn')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Ngày tạo')),
            ],
        ),
    ]
