# Relay vNext — план локального MCP-фасада

**Проект, а не работающий коннектор.** Контрольный снимок исходников: [4c19a76](https://github.com/nurislamtagirov444-wq/hydrac/tree/4c19a767563a70b40e330779fdde2e11e3103dba). Требования: [Astra №3 v0.2](https://github.com/nurislamtagirov444-wq/hydrac/blob/00dc159edd7c0ff87a030442b1705a3b7979508a/docs/relay/astra-3/Astra-3-Relay-v0.2-design.md). На просмотренном SHA имеются отдельно Store, Security, Events и тесты будущего FixtureService; сквозной сервис ещё не подтверждён. Сначала завершить этап 2 и получить GREEN на его SHA. Ни один результат ниже не доказывает OAuth, подписку реального Dot, внешний запуск или независимость удалённых участников.

## 1. Граница исполнения

Предлагаемые файлы:

- `ssfx/relay_vnext/mcp.py`: чистый адаптер `FixtureMCP(service).handle(frame: bytes, *, identity: HostIdentity) -> bytes | None`.
- `tests/test_relay_vnext_mcp.py`: RED → GREEN в действующем изолированном CI с временной БД.

Фасад вызывает только публичный для тестового хоста `FixtureService.handle(raw, payload, identity)`. Он не обращается напрямую к SQLite, не вызывает `Store.arm`, `record_fact`, `seed_fixture_approval`, не выбирает аккаунт, не получает токены, не открывает сокеты и не запускает процессы. Внешнего HTTP-сервера нет. Подстановка вымышленного HostIdentity разрешена только тестовому хосту; ни аргументы инструмента, ни RPC metadata не устанавливают полномочия. Запретить вызов через этот фасад с identity.channel, отличным от member. Права и ревизии проверяет сервис в общей транзакции. Не держать в фасаде кэш авторизаций, ответов или назначений.

MCP-фрейминг: использовать узкий stateless-профиль `2026-07-28` и опыт существующего `ModernContinuityMCP` (не изменяя его). Только `server/discover`, `tools/list`, `tools/call`. Проверять UTF-8, ограничение 65 536 байт на вход и ответ, один JSON-объект без дублей ключей на любой глубине, конечные числа, тип и допустимость RPC ID. Сообщение без ID не вызывает сервис. Никакого автоотката к старому протоколу. Проверить требуемые поля `params._meta`, в том числе `io.modelcontextprotocol/protocolVersion` и `io.modelcontextprotocol/clientCapabilities`; игнорировать сведения клиента как источник личности. При несовместимой версии возвращать ошибку протокола. Результат успешного RPC имеет `resultType: "complete"`, стандартный MCP content; предметный отказ инструмента — `isError: true`, нейтральное сообщение. Детали БД, исключения и секреты не выводить. ID RPC служит корреляции одного обмена, но не ключом идемпотентности.

`server/discover` объявляет только `supportedVersions: ["2026-07-28"]` и `capabilities: {"tools":{}}`; **events не объявлять**. `tools/list` перечисляет только методы, реализованные сервисом и прошедшие тесты данного кандидата. `tools/call` принимает имя из этого же фиксированного списка и объект аргументов; произвольная маршрутизация по имени метода и fallback запрещены. Не показывать запрещённые инструменты даже если вызывающий подставляет имя вручную. Не принимать identity, role, channel, epoch доступа, имя аккаунта, сырой метод или произвольный payload. Нет подключения, wake, внешнего назначения, плагина или URL.

## 2. Схемы и разрешённые вызовы

Все поля в таблицах обязательны, если не помечены «необязательное». Каждый inputSchema — объект с `additionalProperties:false`. Общие свойства для всех методов:

| Тип | Ограничение JSON Schema и повторная проверка в Python |
| --- | --- |
| id | string, 1..96 символов, «^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$». Использовать точное fullmatch, без пробелов/переводов строки. Общая допустимая часть форматов Store/Security. |
| rev | integer, 0..9007199254740991, не bool, не 1.0; 0 означает создание только там, где явно определено. |
| sha | string, «^[0-9a-f]{64}$», exact fullmatch, 64 байта. |
| text-id | id: только ограниченная метка в локальной БД, не URL, путь, команда или текст промпта. |

Общая пара `project:id, queue:id`; для записи также `key:id, version:rev`. Фасад фиксирует `v=1`, имя security method, строит канонический routing envelope, а остальные разрешённые аргументы передаёт как отдельный предметный payload. Сервис повторно проверяет схему и scope; JSON Schema не является проверкой полномочий.

### Первое включение — существующие операции этапа 2

| Имя MCP | Аргументы сверх общей пары | Envelope method / payload | Условие допуска |
| --- | --- | --- | --- |
| relay_submit | key:id, version:rev (0), approval_id:id, task_id:id, recipient:id, digest:sha | submit / четыре последних поля | coordinator; намерение заранее внесено только тестовым хостом; сверка идентификаторов и digest; повтор не создаёт новый outbox |
| relay_claim | task:id, key:id, version:rev (>0) | claim / {} | текущий назначенный worker, свободный синтетический слот, актуальная ревизия |
| relay_status | task:id | status / {} | coordinator своей очереди либо назначенные worker/observer/reviewer; чужой и отсутствующий объект дают одинаковый отказ |

Пример полной схемы для `relay_claim` (все id-поля используют тот же шаблон):

```json
{
  "type": "object",
  "properties": {
    "project": {"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"},
    "queue": {"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"},
    "task": {"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"},
    "key": {"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$"},
    "version": {"type":"integer","minimum":1,"maximum":9007199254740991}
  },
  "required":["project","queue","task","key","version"],
  "additionalProperties":false
}
```

Аннотации: status readOnlyHint=true; submit/claim readOnlyHint=false, не считать локальное резервирование безвредным чтением. Для всех openWorldHint=false. Аннотация полезна клиенту, но не выдаёт разрешений. Не обещать идемпотентность нового ключа.

Тип ответа первого включения: объект с `fixture_only: true, external_execution_verified: false`, ограниченный снимок `task_id:id, state:enum[QUEUED,CLAIMED,UNKNOWN,RELEASED,CONFLICT], epoch:rev, revision:rev (>0), held:bool, spent:bool`. Не публиковать внутреннюю таблицу, не выдавать «permit», токен, внешний run ID, ссылку или утверждение READY. Точный допустимый повтор возвращает ту же предметную квитанцию, включая исходную revision; для актуального состояния нужен отдельный status. Время внешнего старта и исполнение не измеряются.

### Следующее расширение — пока выключено

Полномочие в security.py само по себе **не означает реализованный метод**. Этап 2 намеренно поддерживает только submit/claim/status и внутренние report.arm/report.receipt; другие методы возвращают ошибку unsupported. Не добавлять следующие инструменты в tools/list и не обслуживать, пока сервис не реализует указанные контракты и отрицательные тесты.

| Кандидат MCP | Аргументы сверх общей пары | Envelope method / payload | Условия перед включением |
| --- | --- | --- | --- |
| relay_whoami | нет | whoami / {} | вернуть только свой subject, роль, epoch доступа и scope; не выдавать чужой состав; только текущий grant |
| relay_inbox | limit: integer 1..50; cursor: string max 512 (необязательное) | inbox / limit,cursor | фильтрация назначений до пагинации; coordinator — своя очередь, worker/reviewer — только свои назначения; непрозрачный курсор привязан к subject, scope, фильтру, версии прав, сроку; никаких глобальных totals |
| relay_report_heartbeat | task:id, key:id, version:rev (>0), claim_epoch:rev (>0), sequence:rev (>0) | report.heartbeat / epoch,sequence | текущий worker и аренда; обновить только активность; не продлевать срок, не менять права или spent |
| relay_report_fail | task:id, key:id, version:rev (>0), claim_epoch:rev (>0), reason: enum[fixture_cancelled,fixture_failed,fixture_timeout] | report.fail / epoch,reason | текущий worker; до arm явное закрытие эпохи, после arm UNKNOWN/удержание; не считать fail фактом N или E |
| relay_report_result | task:id, key:id, version:rev (>0), claim_epoch:rev (>0), artifact_id:text-id, artifact_sha256:sha, artifact_bytes:rev, criteria_version:id | report.result / epoch,artifact_id,artifact_sha256,artifact_bytes,criteria_version | текущий worker; неизменяемое заявление; локальный тестовый артефакт, проверка байтов и области, отдельно от исполнения |
| relay_report_verify | task:id, key:id, version:rev (>0), result_version:id, decision:enum[accepted,rejected,review_blocked], criteria_version:id | report.verify / result_version,decision,criteria_version | другой назначенный reviewer; сверять каждый критерий и доказательство из fixture registry; один verdict не снимает удержание |

Эти схемы — план конкретных контрактов для последующего расширения сервиса, не документы «готовых инструментов». Для verify до включения дополнить payload строгой структурой решения по каждому критерию (например, ограниченный массив уникальных criterion_id, decision, evidence_sha256) и проверить отсутствие непроверенных критериев. Пока registry, курсор, последовательности, lease deadline и result/review ledger не реализованы и не проверены, эти методы остаются **UNSUPPORTED**, включая их вызов по имени.

**Никогда не доступны модели:** report.arm, report.receipt, enroll, seed/configure_grant/revoke, pause/resume, прямой SQL, подписка или запуск. Внутренние синтетические arm/receipt остаются исключительно у отдельного тестового хоста с доверенным каналом. Публичный report означает заявление исполнителя/проверяющего, а не наблюдательную квитанцию. Никаких псевдометодов произвольного выполнения и никаких событий, способных запустить модель.

## 3. Матрица тестов до включения

| № | Сценарий | Критерий |
| --- | --- | --- |
| F01 | discover ровно поддерживаемой версии | tools объявлены; events отсутствуют; неподдерживаемая версия и initialize не открывают fallback |
| F02 | list и ручной tools/call | фактический allowlist совпадает с дескрипторами; arm/receipt/enroll, произвольные имена и выключенные методы отвергаются без обращения к сервису |
| F03 | Некорректный UTF-8, >64 KiB, массив вместо объекта, duplicate keys в глубине, NaN, bool вместо integer, лишние поля | ошибка до изменения БД; уведомление без id не делает запись; ошибки не содержат входные данные |
| F04 | Подмена subject/role/channel через args или metadata, internal HostIdentity у фасада | deny; снимки и квитанции отсутствуют, сервис не получает подменённую личность |
| F05 | submit/claim/status с корректными тремя fixture-ролями | QUEUED → CLAIMED; status показывает только текущую ревизию, никто не получает разрешение на внешний запуск |
| F06 | Повтор ключа с точным/изменённым содержимым; новый ключ для старого согласия | один task и outbox, сохранённый ответ; конфликт на изменение; второй submit не создаёт согласие |
| F07 | Два конкурентных claim на одну ревизию | один успешный, другой отказ, одна активная эпоха |
| F08 | Запросы к чужому проекту/очереди/назначению и к отсутствующему объекту | один безопасный тип ошибки и содержание без утечки идентификатора |
| F09 | Отзыв между вызовами и повтор после отзыва, reopened DB | даже известный ключ не возвращает защищённую квитанцию; нет stale-auth cache |
| F10 | Ошибка транзакции до записи квитанции, повтор после исправления | нет частичной записи; нет fallback на Store или иной аккаунт |
| F11 | Проверка результатов | isError и structuredContent согласованы; одна ограниченная квитанция; нет URL, bearer, run permit, провайдерских заявлений; не обещать живой статус |
| F12 | Запуск расширения whoami/inbox/report | отдельные тесты на собственные scope/cursor, отзыв и пагинацию, stale epoch, неизменность согласия, закрытие до arm/удержание после arm, чужую проверку и полноту критериев; до GREEN инструменты отсутствуют |

Тестировать полный фрейм → фасад → сервис → SQLite → повтор после открытия БД. Моки допустимы только для выбора локальных вымышленных личностей и проверки того, что запрещённый вызов не достигает сервиса. В отчёте указать отдельные RED/GREEN SHA, число тестов, CI URL, набор реально заявленных инструментов. Не смешивать с историческим LIVE-01, нагрузкой или пилотом.

## 4. Пакет и будущая установка

Сейчас сохранять только исходный модуль, тесты, схемы/дескрипторы и инструкцию на русском. **Не создавать** account plugin, Site, публичный endpoint, фиктивный `mcp.json`, OAuth-приложение или подписку. Проверяемый source ZIP при необходимости должен включать только относительные пути исходников, тестов и документации, без ключей, БД, приватных ID и конфигурации реального окружения; это не устанавливаемый коннектор.

Позднее и только по отдельному согласованию владельца:

- При выборе Sites: его публикация с `capabilities:["mcp"]` создаёт канонический приватный плагин. Нельзя создать второй обёрточный плагин. Доступ к Site и плагину раздельный; персональные Site-плагины не распространяются напрямую между Plus-аккаунтами. Для Business/Enterprise допустимо совместное рабочее пространство, где каждый участник самостоятельно устанавливает и подключает плагин. Реальных двух подходящих участников ещё не подтверждено.
- Текущий доступный Sites runtime — Worker + D1; Python SQLite нельзя просто скопировать в него. Сначала доказать транзакционную совместимость, независимую durable-копию, проверяемую личность и отзыв полномочий. Для Events безопасная привязка callback, проверенный публичный IP/TLS, подпись, outbox, повторы и отдельная проба обязательны; поддержка на конкретном маршруте не подтверждена.
- Для внешнего уже проверенного HTTPS MCP сервера возможен отдельный portable Agent Plugins пакет `plugin.json` + `mcp.json` с действительным URL и механизмом авторизации. Не подставлять демонстрационный или угаданный URL. Создание приватного ZIP не означает подключение приложения; импорты не наследуют доступ. Secure MCP Tunnel требует API-ключа и прав Platform/workspace.
- MCP Events не предоставляет согласие на работу и не доказывает фактический запуск. Только пользователь каждой доступной беседы задаёт мониторинг; после отдельных разрешений и проверки безопасного маршрута возможен безвредный пилот. Без них: UNSUPPORTED/UNENROLLED, ноль реальных запусков. Не обходить лимиты и не менять аккаунт для повторного старта.

### Официальные источники

- [Modern MCP specification / 2026-07-28 changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog)
- [Build an MCP server](https://developers.openai.com/plugins/build/mcp-server)
- [Connect and test a plugin](https://developers.openai.com/plugins/deploy/connect-chatgpt)
- [MCP Events](https://developers.openai.com/plugins/build/mcp-events)
- [Authentication](https://developers.openai.com/plugins/build/auth)
- [Package a plugin](https://developers.openai.com/plugins/build/plugins)
- [Sites plugin availability and sharing](https://help.openai.com/en/articles/20001547-hosting-a-plugin-with-chatgpt-sites)
- [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)
