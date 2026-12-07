import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.utils import timezone


class Command(BaseCommand):
    help = 'Sao lưu cơ sở dữ liệu (SQLite hoặc PostgreSQL) vào thư mục backups/.'

    def add_arguments(self, parser):
        parser.add_argument('--output', help='Đường dẫn tệp sao lưu tuỳ chọn.')
        parser.add_argument(
            '--keep', type=int, default=7, help='Số bản sao lưu giữ lại (mặc định 7).'
        )

    def handle(self, *args, **options):
        connection = connections['default']
        vendor = connection.vendor
        backup_dir = Path(settings.BASE_DIR) / 'backups'
        stamp = timezone.localtime().strftime('%Y%m%d-%H%M%S')
        if options.get('output'):
            destination = Path(options['output']).expanduser().resolve()
        else:
            backup_dir.mkdir(parents=True, exist_ok=True)
            suffix = '.sqlite3' if vendor == 'sqlite' else '.dump'
            destination = backup_dir / f'studyflow-{stamp}{suffix}'

        if vendor == 'sqlite':
            source = connection.settings_dict.get('NAME')
            if not source or source == ':memory:' or not Path(source).exists():
                raise CommandError('Không tìm thấy tệp SQLite để sao lưu.')
            with sqlite3.connect(source) as source_db, sqlite3.connect(destination) as target_db:
                source_db.backup(target_db)
        elif vendor == 'postgresql':
            pg_dump = shutil.which('pg_dump')
            if not pg_dump:
                raise CommandError('Không tìm thấy pg_dump trong PATH.')
            settings_dict = connection.settings_dict
            env = os.environ.copy()
            if settings_dict.get('PASSWORD'):
                env['PGPASSWORD'] = settings_dict['PASSWORD']
            command = [
                pg_dump,
                '--format=custom',
                '--no-owner',
                '--file',
                str(destination),
                '--host',
                str(settings_dict.get('HOST') or 'localhost'),
                '--port',
                str(settings_dict.get('PORT') or '5432'),
                '--username',
                str(settings_dict.get('USER') or ''),
                str(settings_dict.get('NAME') or ''),
            ]
            subprocess.run(command, check=True, env=env)
        else:
            raise CommandError(f'Chưa hỗ trợ sao lưu cho {vendor}.')

        self._prune(backup_dir, options.get('keep', 7), destination)
        self.stdout.write(self.style.SUCCESS(f'Đã sao lưu vào {destination}'))

    def _prune(self, directory, keep, newest):
        if keep <= 0 or not directory.exists():
            return
        backups = sorted(
            [path for path in directory.glob('studyflow-*') if path.is_file()],
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for stale in backups[keep:]:
            if stale != newest:
                stale.unlink(missing_ok=True)
