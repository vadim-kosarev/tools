# Frigate

## Запуск / Обновление

Рабочая директория: `frigate`

```powershell
cd C:\dev\github.com\vadim-kosarev\tools\frigate
```

**Обновить и запустить:**
```powershell
docker compose pull
docker compose up -d
```

**Просто запустить (без обновления):**
```powershell
docker compose up -d
```

## Backup

### PostgreSQL (события, метаданные)

Настроен автоматический бэкап через контейнер `postgres-backup` (образ `postgres:18`,
скрипты `postgres-backup/backup.sh` и `schedule.sh`):
- `pg_dumpall` стримится напрямую в `gzip -9` (без промежуточного `.sql` на диске)
- Расписание: по субботам после 03:00 (`postgres-backup/schedule.sh`, проверка раз в 10 минут); при старте контейнера бэкап не делается, повторно в тот же день не запускается
- Хранение: 3 последних дампа (`KEEP_LAST`), остальные удаляются после успешного бэкапа; дамп пишется в `.tmp` и переименовывается только после проверки `gzip -t`, поэтому битый файл не вытесняет хороший
- Архивы `frigate-YYYYMMDD.sql.gz` пишутся в `K:\frigate\backups\postgres`

Запуск: `docker compose up -d postgres-backup`

### SQLite (frigate.db)

Внутренняя БД Frigate (`./config/frigate.db`) — не бэкапится автоматически.
Frigate создаёт `backup.db` при обновлениях, но это не полноценный бэкап.

### Media (записи камер)

Хранятся в `K:\frigate` с встроенной ротацией:
- motion: 14 дней (per-camera) / 30 дней (global)
- alerts/detections: 180 дней (per-camera) / 30 дней (global)

Внешний бэкап медиа не настроен. Общая сводка по всем бэкапам - в [корневом README](../README.md#бэкапы-сводка).

## Video Search

Штатный семантический поиск Frigate (`/api/events/search`) занимает 40-65 секунд на запрос —
причина в том, как jina-clip-v2 экспортирован в Frigate (полный vision-forward на пустую картинку
даже для текстового запроса). Отдельный sidecar `video-search/` держит копию эмбеддингов в
Postgres+pgvector и считает текстовый запрос напрямую через text-only путь модели. Подробности,
архитектура и запуск — [`video-search/README.md`](video-search/README.md).

Веб-интерфейс: `http://brightsky:8768` (локально) / `https://vkosarev.name:8769` (через frpc)

## Детектор

Используется дефолтный CPU-детектор (TFLite SSD MobileNet). GPU (RTX 3060 Ti) занята под
ffmpeg hwaccel (декодирование потоков), semantic search (jina embeddings) и face recognition.

ONNX-детектор с TensorRT **не использовать** — компиляция engine при старте зависает на 20+ минут
и не завершается. Модели лежат в `/config/onnx/`, конфиг закомментирован в `config.yaml`.

### TODO

- [ ] Бэкап `frigate.db` (cron-копия в `K:\frigate\backups\sqlite`)
- [ ] Вынос дампов на внешнее хранилище (NAS, S3)
