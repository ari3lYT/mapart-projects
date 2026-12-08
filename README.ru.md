[English](README.md) · **Русский**

# Проекты мап-артов

Самостоятельная версия Mapart Hub для совместной постройки. Участники получают отдельные карты, скачивают схемы и сдают результат на проверку.

[Открыть Mapart Hub](https://d2omg.ru/mapart/)

- Загружайте ZIP со схемами и смотрите общее превью мозаики. Схемы шире карты делятся на части по 128×128 блоков.
- Смотрите материалы по каждой карте, назначайте строителей и отслеживайте сдачу.
- У проекта свой список участников. Данные хранятся в SQLite.

## Быстрый запуск

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
gunicorn --workers 1 --bind 127.0.0.1:8877 wsgi:application
```

Откройте `http://127.0.0.1:8877/mapart/`. Для постоянной установки укажите каталог `MAPART_PROJECTS_DATA` и собственный секрет `MAPART_PROJECTS_SECRET`. За HTTPS-прокси установите `MAPART_PROJECTS_SECURE=1`. При необходимости добавьте публичный origin через `MAPART_PROJECTS_ALLOWED_ORIGINS`. Порог свободного места для импорта задаёт `MAPART_PROJECTS_MIN_FREE_GIB`.

Команда `python -m unittest discover -v` проверяет создание проекта, импорт и выгрузку синтетической схемы.

[Лицензия MIT](LICENSE)
