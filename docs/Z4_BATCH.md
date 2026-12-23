# Z4 · SSFX batch command center (Linux)
УБ-исследование 23.12.2026; КР: проверяем утверждения и реальные сбои, не считаем фикстуры реальными ИИ. Задание #5, ветка ss-fx-z4. Работа внешних команд B/C пока не подтверждена; шесть локальных специалистов подготовили решение независимо.

## Цель и смысл счётчиков
Одной строкой задать работу выбранной группе или одиночной цели, создать сотни независимых задач, наблюдать фактические состояния и результаты. Это **рабочий локальный прототип**: встроенные цели fixture/analyst, fixture/builder, fixture/reviewer — детерминированные локальные исполнители, не реальные модели. 300 заданий = 300 уникальных операций в очереди; группа распределяет их по кругу, не умножает и не запускает 300 одновременно. `provider_calls=0` — никакого ввода аккаунтов, внешних запросов/кредитов. Результат — проверяемый receipt, не сгенерированный ИИ текст.

## УБ: сравнение
Обзор по Z3: 276 уникальных карточек, 112 именных README; новый Z4 скрининг QA: выборки topic:task-queue/workflow-engine/job-queue/workflow-orchestration, archived:false stars:>50, 60/100/62/52 карточки, 253 уникальных репозитория после дедупликации. Отдельно прочитаны README Asynq, RQ, Huey, Airflow, Conductor, Temporal, Prefect, Argo Workflows, Hatchet. Не складываем пересекающиеся списки и не называем карточки полноценными аудитами.

- **SQLite WAL + bounded worker pool** — лучший для одного Linux и до 1000 работ за запуск: транзакция создания, персистентные идентификаторы, ноль внешних сервисов, измеряемая параллельность. [SQLite transactions](https://www.sqlite.org/lang_transaction.html)
- [RQ](https://github.com/rq/rq), [Celery](https://docs.celeryq.dev/en/stable/userguide/tasks.html) — полезны при нескольких worker-процессах/хостах, но broker, ACK/retry не гарантируют exactly-once внешнего вызова. Избыточны для тестового одного хоста.
- [Temporal](https://docs.temporal.io/activity-definition) / [Hatchet](https://github.com/hatchet-dev/hatchet) — долговечные workflow для многих сервисов. Не добавляем кластер, пока нет реальной потребности; заимствуем модель событий и отказоустойчивость.
- [Ray Data batch inference](https://docs.ray.io/en/latest/data/batch-inference.html) / [bounded pending tasks](https://docs.ray.io/en/latest/core/patterns/limit-pending-tasks.html) — распределённый inference и backpressure; не нужен для 300 локальных фикстур.
- [Prefect work pools/queues](https://www.prefect.io/docs/v3/concepts/work-pools), [Dagster runs](https://dagster.io/docs/guides/operate/webserver) — референсы панели мониторинга, не добавляем целую их инфраструктуру.
- Для реальных официальных адаптеров: [OpenAI Platform Batch](https://developers.openai.com/api/docs/guides/batch), [rate limits](https://developers.openai.com/api/docs/guides/rate-limits), [Gemini API Batch](https://ai.google.dev/gemini-api/docs/batch-api), [Gemini project quotas](https://ai.google.dev/gemini-api/docs/rate-limits), [Anthropic Message Batches](https://platform.claude.com/docs/en/build-with-claude/batch-processing). Асинхронный provider batch ≠ сотни realtime подписочных запросов; для проекта/организации независимые квоты и биллинг, нельзя переносить потребительскую подписку, подменять аккаунт, обходить ограничения или автоматически повторять неизвестную отправку. [ChatGPT SIWC](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) документирует account Responses, не подтверждает доступ к API Batch. Никаких живых вызовов в этом прототипе.

## Реализация
`ssfx/batch.py`: SQLite WAL, atomic create (идентификатор и хеш входа + строки работ), bounded pool до 16 workers и lock на БД, уникальные ID, статус/результаты; повтор того же запроса не дублирует, конфликт — отказ. После сбоя running становится unknown, queued можно исполнить; отмена только queued, ошибки не повторяются автоматически. Граница на одну БД 64 запуска/32k jobs. Приватный каталог 0700 / БД 0600 через CLI.
`ssfx/batch_cli.py`: submit, run, work, status, cancel, results, serve; JSON stdout, JSONL по заданиям, точный request ID. `ssfx/batch_web.py`: HTTP локально 127.0.0.1, проверка Host/Origin/Content-Length/JSON, никаких функций произвольного shell, файлов или внешних запросов. `ssfx/batch_dashboard.html`: реальная форма, история, фильтр, мониторинг обновляется из БД, явно FIXTURE, выбор группы/одного target, видимые счётчики и receipts; без CDN. `build_z4.py`: одиночный zipapp только stdlib.

## Контракт приёмки
- 300 уникальных задач и receipts, 100 на цель из fixture-3; одиночные fixture-analyst/builder/reviewer получают весь поток. 0 provider calls; пик <= запрошенной параллельности.
- Параллельные запускатели, повтор, конфликт и границы, отмена только очереди. Реальное завершение subprocess после claim -> неизвестный исход, без повтора. Тесты не проверяют денежный бюджет, потому что живых вызовов здесь нет.
- CLI JSONL для ИИ, HTTP /api/snapshot, POST /api/runs, POST /api/cancel; чужой Host/Origin, oversize и произвольная маршрутизация отклоняются.
- CI Ubuntu 24.04, закреплённые версии/хеши библиотек браузерного теста. Проверка исходников и zipapp, отдельная реальная CLI очередь 300; Chromium открывает настоящий сервер, отправляет форму, проверяет 300/300/0 и тот же ID после reload, захватывает реальные PNG. Не выдавать макет за живое API или обычный screenshot за тест.

## Локальный запуск Linux
```sh
umask 077
D=$(mktemp -d)
python3 -m ssfx.batch_cli run --db "$D/jobs.sqlite" --group fixture-3 --jobs 300 --concurrency 4 --request-id z4-1 --prompt 'Проверь задачу'
python3 -m ssfx.batch_cli status --db "$D/jobs.sqlite" --request-id z4-1
python3 -m ssfx.batch_cli results --db "$D/jobs.sqlite" --request-id z4-1 --jsonl
python3 -m ssfx.batch_cli serve --db "$D/jobs.sqlite" --port 8789
```
Открыть http://127.0.0.1:8789. Или standalone: `python3 build_z4.py`, заменить `python3 -m ssfx.batch_cli` на `python3 dist/ssfx-batch.pyz`. Для продолжения очереди после сбоя inspect status, `work` исполняет только queued. UI использует локальный сервер, не публичный сайт.
