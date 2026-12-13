# Immich

## Запуск / Обновление

Рабочая директория: `immich\docker`

```powershell
cd C:\dev\github.com\vadim-kosarev\tools\immich\docker
```

**Обновить и запустить:**
```powershell
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml build --pull
docker compose -f docker-compose.prod.yml up -d
```

- `pull` — скачивает свежие образы (redis, postgres, ML, etc.)
- `build --pull` — пересобирает кастомный immich-server (Dockerfile с UTF-8 патчем)
- `up -d` — пересоздаёт контейнеры с новыми образами

**Просто запустить (без обновления):**
```powershell
docker compose -f docker-compose.prod.yml up -d
```

## Failover (если упал brightsky)

starlight держится в режиме спящего резерва: там запущен только standby-Postgres, который
стримит WAL с brightsky.

Если `https://vkosarev.name:7601` отдаёт `502` из-за падения brightsky — на **starlight**
запустить:
```powershell
cd C:\dev\github.com\vadim-kosarev\tools\immich\docker
.\failover-to-starlight.ps1
```
Промоушен необратим: после него вернуть warm standby можно только пересидингом с нуля.

Полный сценарий эксплуатации (спящий режим, проверки, failover, возврат на brightsky,
пересидинг, типовые грабли) — [`README.failover.md`](README.failover.md).
Проектное обоснование и история проверок — [`.ai/20260708.003_ha_failover_plan.md`](.ai/20260708.003_ha_failover_plan.md).

## Backup

### Database (PostgreSQL)

Бэкап БД настроен и работает из коробки:
- Встроенный механизм Immich (`backupDatabase`) делает `pg_dump` по cron-расписанию
- Расписание настраивается в Admin UI: Administration -> Settings -> Backup Database -> `cronExpression`
- По умолчанию: раз в сутки в 02:00 (время контейнера Immich без `TZ`, то есть UTC = 05:00 МСК)
- Дампы пишутся в контейнере в `/opt/backup`, на хосте маппится в `${UPLOAD_LOCATION}/photos/backups` (`K:\immich\upload\photos\backups`)
- Хранится последних 2 дампа (Admin UI -> Backup -> Keep last amount); размер дампа после удаления `face_finder` около 1.4 ГБ
- ML-контейнер: `MACHINE_LEARNING_MODEL_REVISION=v2` (обход OCR-бага #32512 в v3.3.x), см. `.ai/20261018.004_...md`

### Media files

Бэкап медиафайлов (`K:\immich\upload\photos`) - не настроен.

### Копирование дампов на внешний диск

Скрипт `backup-db.ps1` копирует последний дамп из `K:\immich\upload\photos\backups` в `BACKUP_DESTINATION` из `docker/.env` (сейчас `\\luigi\data\backups\immich`).
- Расписание: еженедельно, воскресенье в 04:00 (через cron-win, см. `crontab.txt`); старые копии не удаляются
- Пропускает копирование если файл уже скопирован (сравнение по размеру)

## Face Finder

> **Отключён с 2026-10-18:** сервис убран из `docker-compose.prod.yml`, схема `face_finder` удалена из БД immich
> (она весила 79 ГБ и раздувала дампы с 1.35 ГБ до 92 ГБ). Исходники оставлены. Подробности и копия малых таблиц —
> [`.ai/20261018.004_upgrade_v3.3.3_face_finder_removal_ml_ocr.md`](.ai/20261018.004_upgrade_v3.3.3_face_finder_removal_ml_ocr.md).
> Блок ниже описывает прежнюю работу сервиса.

Веб-приложение для управления лицами в базе Immich (rich client SPA + REST API).

- Веб-интерфейс: `http://brightsky:8767` (локально) / `https://vkosarev.name:8767` (через frpc)
- **Persons** — список всех персон с thumbnails, поиском и счётчиком лиц; кнопка Merge на каждой карточке
- **Assets** — все файлы с найденными лицами; индикатор доли именованных лиц
- **Unassigned** — face-crops без назначенной персоны с бейджем в сайдбаре
- **Merge** — объединение двух персон (Immich API) с историей в face_finder.merge_log
- Face-crops генерируются на лету (Pillow: bbox → crop из preview → resize 200×200)
- DB: читает из Immich public schema, пишет только в face_finder schema

**Сборка и запуск:**
```powershell
docker compose -f docker-compose.prod.yml build face-finder
docker compose -f docker-compose.prod.yml up -d face-finder
```

## Face Search

Sidecar-контейнер для поиска людей по фото лица в базе Immich.

- Веб-интерфейс: `http://brightsky:8765` (локально) / `https://vkosarev.name:8766` (удалённо)
- Вставить фото (Ctrl+V / drag-drop) — получить список совпадений с thumbnails
- Результаты >= 50% match показываются сразу, слабые скрыты под выезжающую панель
- Ссылки на людей ведут в Immich (домен подбирается автоматически по hostname браузера)
- Использует Immich ML (`/predict`) для извлечения эмбеддингов — не тащит InsightFace/ONNX локально
- Ищет по pgvector в базе Immich (cosine distance), результаты объединены по всем настроенным аккаунтам и отсортированы вместе
- Каждая карточка результата помечена бейджем с именем аккаунта-владельца персоны
- Проксирует thumbnails через `/api/thumb/{owner_id}/{person_id}` (решает проблему аутентификации, ключ выбирается по владельцу)
- Проброшен наружу через frpc (`8765 → 8765`, nginx на VPS слушает на `8766`)

**Сборка и запуск:**
```powershell
docker compose -f docker-compose.prod.yml build face-search
docker compose -f docker-compose.prod.yml up -d face-search
```

**Env vars** (берутся из общего `.env`, можно переопределить):
- `FACE_SEARCH_API_KEYS` — API keys аккаунтов через запятую; поиск объединяет библиотеки (person.ownerId) всех перечисленных аккаунтов. Ключи резолвятся в userId через `/api/users/me` лениво, с self-healing retry, если immich-server ещё не поднялся
- `IMMICH_API_KEY` — fallback, если `FACE_SEARCH_API_KEYS` не задан (один аккаунт; создать в Immich UI: User Settings -> API Keys)

**Важно:** на VPS nginx для `vkosarev.name:8766` нужен `client_max_body_size 10m;` (base64-картинки больше дефолтного 1MB).

### TODO

- [ ] Бэкап медиафайлов
