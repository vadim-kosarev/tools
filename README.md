# tools

Коллекция самостоятельных утилит и self-hosted сервисов: домашняя инфраструктура (фото, видеонаблюдение, VPN),
AI/RAG-инструменты, транскрибация аудио, разовые скрипты для конвертации и выгрузки данных.

Каждая папка — независимый проект со своими зависимостями и (обычно) собственным `README.md`.
Общих правил для агента — смотри `CLAUDE.md` и сабмодуль `claude/`.

```mermaid
mindmap
  tools
    Self-hosted сервисы
      immich (фото, лица)
      frigate (видеонаблюдение, ANPR)
      happ (VLESS-прокси из подписок)
      nginx (reverse proxy)
      prometheus (мониторинг)
      3x-ui-exporter
    AI / RAG
      RAG (агент по docx + MCP-тулы)
      bReader (саммари книг FB2)
      lChain (эксперименты с LangChain)
    Транскрибация
      all_good/scan_transcribe.py (GigaAM-v3: звонки, диктофон)
      transcribe (диаризация и разовые прогоны)
    Обработка видео
      all_good (нарезка повторов фразы из сериала по GigaAM-v3)
    Загрузка видео
      download-premier-one
      download-vk-video
    Автоматизация
      cron-win (cron поверх Task Scheduler)
      win-lang-indicator (раскладка в трее)
    Разное
      py (конвертация, теги, дубликаты)
      raif.xml-to-1c (выписки банка -> 1С)
      emias (выгрузка из ЕМИАС.ИНФО)
```

## Self-hosted сервисы

| Проект | Описание |
| --- | --- |
| [`immich/`](immich/README.md) | Self-hosted фотохранилище (Docker). Плюс два собственных сервиса: [`face-finder`](immich/face-finder/README.md) — SPA для управления/объединения персон, `face-search` — поиск человека по фото лица (pgvector + Immich ML) |
| [`frigate/`](frigate/README.md) | NVR для IP-камер: детекция объектов, ANPR, бэкап событий в Postgres |
| [`happ/`](happ/README.md) | VLESS-прокси на хосте из подписок и прямых ссылок (Xray-core): пинг, проверка трафика, переключение при отказе, дашборд |
| `nginx/` | Кастомный образ nginx (reverse proxy + dnsmasq/hostapd для роутинга) |
| [`prometheus/`](prometheus/README.md) | Мониторинг: Prometheus + экспортеры (windows_exporter, iperf, internet-access) |
| `3x-ui-exporter/` | Патч entrypoint для `m4l3vich/3x-ui-prometheus-exporter` (совместимость со старыми версиями 3x-ui) |

## AI / RAG

| Проект | Описание |
| --- | --- |
| [`RAG/`](RAG/README.md) | RAG-агент по локальной документации `.docx`/`.md`: ClickHouse + bge-m3 + LLM в Ollama, всё локально. 13 инструментов базы знаний доступны агенту и внешним клиентам по MCP (Streamable HTTP и stdio) |
| [`bReader/`](bReader/README.md) | Разбор книг FB2 на секции и генерация саммари через Ollama |
| `lChain/` | Черновые эксперименты с LangChain (`check_lChain.py`) |

## Транскрибация

| Проект | Описание |
| --- | --- |
| [`all_good/scan_transcribe.py`](all_good/README.md#транскрибация-записей) | **Основной способ**: пакетная транскрибация звонков и диктофонных записей (**GigaAM-v3**, границы реплик по паузам речи). Запуск по папкам — `transcribe/cron.cmd` |
| [`transcribe/`](transcribe/README.md) | Прежние скрипты транскрибации на **GigaAM-v3**: простая транскрибация, разбивка на блоки, диаризация спикеров, пакетная обработка директорий |

## Обработка видео

| Проект | Описание |
| --- | --- |
| [`all_good/`](all_good/README.md) | Нарезка повторяющейся фразы из сериала в один файл (GigaAM-v3): проход 1 — распознавание речи всех серий с точными таймстампами по VAD, проход 2 (в разработке) — поиск фразы и нарезка |

## Загрузка видео

| Проект | Описание |
| --- | --- |
| `download-premier-one/` | Набор `.cmd`-скриптов: скачать видео с premier.one, склеить `.ts`, сконвертировать в `.mp4` |
| `download-vk-video/` | Скачивание видео из VK (заголовки запроса + инструкция со скриншотами) |

## Автоматизация

| Проект | Описание |
| --- | --- |
| [`cron-win/`](cron-win/README.md) | PowerShell-скрипт, синхронизирующий `crontab.txt`-файлы (в стиле unix cron) с задачами Windows Task Scheduler |
| [`win-lang-indicator/`](win-lang-indicator/README.md) | Индикатор раскладки клавиатуры в трее (EN/RU, переключение по клику) — замена пропавшего системного индикатора Windows 11 |

## Разное

| Проект | Описание |
| --- | --- |
| [`emias/`](emias/README.md) | Выгрузка протоколов приёмов и анализов из приложения ЕМИАС.ИНФО в PDF (adb, управление экраном телефона) |
| `py/` | Отдельные скрипты: конвертация FB2 в текст с саммари (`ai_read_book.py`), простановка тегов в Google Photos, поиск дубликатов файлов, удаление водяных знаков, PDF -> PNG, превью-картинки |
| `raif.xml-to-1c/` | XSLT-трансформация выписки Райффайзенбанка (XML) в формат 1С (`1CClientBankExchange`) |

## Бэкапы (сводка)

| Что | Кто делает | Куда | Когда | Хранение |
| --- | --- | --- | --- | --- |
| Postgres Frigate (все БД инстанса: `frigate`, `rgzz`, `kshlt`) | контейнер `postgres-backup` (`frigate/postgres-backup/`), `pg_dumpall` | `K:\frigate\backups\postgres\frigate-YYYYMMDD.sql.gz` | по субботам после 03:00 (МСК); при старте контейнера не запускается | 3 последних дампа |
| Postgres Immich | встроенный `backupDatabase` Immich (`pg_dump`) | `K:\immich\upload\photos\backups` | ежедневно 02:00 по времени контейнера Immich (UTC, то есть 05:00 МСК), расписание в Admin UI | 2 последних дампа |
| Копия дампа Immich на другой хост | `immich/backup-db.ps1` через cron-win | `\\luigi\data\backups\immich` | по воскресеньям в 04:00 (МСК) | без ротации, копится |

Не бэкапятся: `frigate.db` (SQLite), записи камер Frigate (`K:\frigate`, только ротация), медиафайлы Immich
(`K:\immich\upload\photos`). Дампы Postgres Frigate лежат на том же диске `K:`, что и данные, во внешнее хранилище не выносятся.
Подробности: [`frigate/README.md`](frigate/README.md#backup), [`immich/README.md`](immich/README.md#backup).

## Документация и отчёты

- `.ai/` — отчёты агента о крупных изменениях (`YYYYMMDD.NNN_название.md`), см. правила в `CLAUDE.md`
- `claude/` — сабмодуль с общими правилами для AI-агента (`CLAUDE.base.md`, `CLAUDE.python.md`)
- `001_farewell_copilot.md` — заметка про переход с GitHub Copilot на Claude