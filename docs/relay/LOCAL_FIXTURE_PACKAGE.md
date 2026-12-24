# Relay: локальный переносимый пакет исходников (fixture-only)

**Статус:** спецификация и тестовый упаковщик; не установленный плагин, не remote MCP, не готовность реальных аккаунтов. Источник: [4cd80e066011aa7ba745573c93b9ef5d729f2d0c](https://github.com/nurislamtagirov444-wq/hydrac/tree/4cd80e066011aa7ba745573c93b9ef5d729f2d0c). [CI 51527871204](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527871204) на этой ревизии завершён успешно; D1 сообщил 794 Python + 40 Node + 584 дополнительных синтетических сценария. Новый тест упаковки в этот исходный прогон не входит.

## Точное содержимое

11 файлов runtime (109434 байт); все в Git имеют mode 100644. Хеши SHA-256 рассчитаны из точных байтов публичных blob, а Git SHA-1 связывает их с закреплённым деревом исходника. Никаких внешних зависимостей: Python 3.11+ со стандартной библиотекой и sqlite3; транзитивно security импортирует task_protocol, а тот coordination. Проверяем на версии Python, где запускается тест; не обещаем переносимость на непроверенные ОС/версии.

| Относительный путь | Байты | Git blob SHA-1 | SHA-256 |
| --- | ---: | --- | --- |
| `ssfx/__init__.py` | 40 | `4cc10cb19ff2c7e06ce6af04c95e7d948fda65f3` | `246f1b24012ba5e30528fd9b94b5c2b27dfebcb6582667a0a5ed680d41093053` |
| `ssfx/coordination.py` | 13451 | `42874e5bd23531d41dd1a10c437b8d9365bbab1d` | `63dc22652c9b4893f12580d6b50d66f6da8d76f9113fc34161c721a8a83ec283` |
| `ssfx/task_protocol.py` | 9214 | `ed04487b971312625ed631acd78f6e7594be215f` | `b8850211d1562b4feccc68f6442a0594a594de4881d66b70089e65f50b8537c3` |
| `ssfx/relay_vnext/__init__.py` | 104 | `b9701f1cbc6eeb7f2a03cdc6b42cae695231bc7d` | `94f2ee0a026b6258dc7c87d87e0f8da3e96aa63160282c9c594f6583d562f6be` |
| `ssfx/relay_vnext/mcp.py` | 19238 | `f0a0831d5df1775da98319e4e6f970222645e131` | `0938f0374af709990d655c70637bdc50a7a0f48e21485c0b645081a450e65741` |
| `ssfx/relay_vnext/results.py` | 9119 | `61904f2c59ba6533ee6c99585c0dd73150e3780c` | `8908ea85a82cab255495bb8e0ad131e8b79a8b3324ba073a6502b571a5118f16` |
| `ssfx/relay_vnext/security.py` | 5964 | `8934615aba6606ec09b5ebd4fe639a53c3a4d112` | `7a0da73a8930331b731fa31113e06a0b994e9aa584fa248699599fc8993baf8e` |
| `ssfx/relay_vnext/service.py` | 18945 | `8fc216c7fe8d0588bd750e41fe89fc5183696a60` | `bc06b5988821e89737fc70449761182bcfa7bef52841881b2923549ef81c1609` |
| `ssfx/relay_vnext/stdio_fixture.py` | 8160 | `c029267220444dcfca8449655262705a5ef23c0e` | `fe1a11d878ed47066f7487fbd68163341ddf42a553ca0e17fccfd505157cfcd7` |
| `ssfx/relay_vnext/stdio_fixture_launcher.py` | 11262 | `5af6f1cfbadecbbd2e182bd5a7c0090aeb595396` | `66a1c36a42ed5e86469dc0303506c67787f99ba7066de53f8b9ad4c3702399ee` |
| `ssfx/relay_vnext/store.py` | 13937 | `ac269451c5ed96544f3bfd2068fd1aeb93d07bd2` | `09a3630d0866ca2199468820980802d539892c94880eccca8a5f9e70c24cf3fb` |

Generated member `MANIFEST.json` (schema 1, pack relay-readonly-fixture-source, source_revision, отсортированные members с path/bytes/git_blob/sha256) описывает эти 11 файлов, не себя. В ZIP ровно 12 regular members; сумма хешей источников и manifest проверяется при чтении. Не включать docs/test, .git, скрытые пути, credentials, config, реальные ID, symlink/hardlink, caches, DB/WAL/SHM, дампы, персональные данные, архивы чатов или другие runtime. Тестовый упаковщик находится только в tests/test_relay_vnext_launcher_package.py и не включается в архив. Новый applied gate и BoundFixtureService не являются зависимостями этого специально изолированного unbound read-only пакета; это НЕ разрешение использовать legacy bypass для реального исполнения.

## Упаковка и проверка

Запуск из доверенной точной рабочей копии с неизменёнными LF-байтами закреплённых 11 файлов:
```text
python -m unittest discover -s tests -p 'test_relay_vnext_launcher_package.py' -v
```

Тестовый helper создаёт два ZIP только в TemporaryDirectory: ZIP_STORED, отсортированные ASCII имена, фиксированное время 1980-01-01 00:00:00, Unix regular mode 0644, отсутствие комментариев/extra fields; manifest canonical ASCII JSON + LF. Сравниваются байты и SHA-256 двух архивов на фактической runtime. При несовпадении хотя бы одного размера/хеша checkout не используется; не менять pins под случайные байты, требуется отдельная новая ревизия. Checkout с auto-CRLF может быть отклонён, это ожидаемо.

До извлечения: exact ordered member set без дублей; безопасные относительные пути только whitelist, тип regular/no symlink, descriptor sizes, ZIP_STORED, ограничение общего размера, CRC и SHA-256/Git blob для каждого файла, точные байты generated manifest. Никакой `extractall` для непроверенного архива. Извлечение только в новую временную директорию с исключительным созданием файлов. Негативные тесты: подменённый исходник, добавочные локальные DB/hidden dump не включаются, source symlink даже с теми же байтами отклоняется; archive symlink, hidden/unlisted/duplicate member, повреждённый source/manifest отказ до создания output dir. Это ограниченный тестовый helper, не универсальный ZIP loader. Источник и архивы не публикуются, тестовые директории удаляются по завершении.

## Автономный local smoke

Из уже проверенного извлечённого source root в существующей разрешённой локальной среде, только после разрешения владельца выполнить учебный прогон, не на настоящей БД:
```text
python -B -m ssfx.relay_vnext.stdio_fixture_launcher init relay-readonly-fixture-v1 /absolute/relay-fixture-demo
python -B -m ssfx.relay_vnext.stdio_fixture_launcher serve relay-readonly-fixture-v1 /absolute/relay-fixture-demo worker-a
```
Вместо /absolute взять существующего канонического контролируемого владельцем родителя; dedicated root ранее не должен существовать. Второй CLI subprocess `serve … worker-b` использует тот же локальный synthetic root; launcher валидирует paired marker и фиксированный профиль. Оба субъекта вымышленные, один OS-user не доказывает независимые аккаунты. Никогда не передавать существующую рабочую БД, не переносить готовую DB вместе с package, не восстанавливать stale-копию или подменять маркер.

Тест запускает extracted source (отдельный cwd и import provenance; isolated Python -I -S -B, без наследования Python path или аккаунтных переменных), выполняет отдельный init, затем A/B subprocess с настоящими OS pipes. Python socket entrypoints явно заблокированы в тестовом child; это не OS-level sandbox/packet capture. Modern discovery: версия 2026-07-28; list: только relay_whoami/relay_status; A получает fixture QUEUED, revision=1, held=false/spent=false, B нейтральное denied, write call не проходит. Exact business table rows после каждого read unchanged; EOF exit 0; extracted source hashes, archive hash и набор файлов остаются точными. DB создаётся рядом, не внутри extracted source или ZIP. Всё описанное — test oracles для нового прогона, не результаты выполнения D3.

Trust boundary: existing Store constructor может делать DDL после read-only marker preflight, это business-read-only. Trusted local owner исключает concurrent file replacement и hostile same-user процессы. Маркер/идентификатор файла не подтверждают свежесть backup, реальную identity или ACL.

## Что реально поддерживает клиент

- В [официальной документации Codex MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) описаны локальные STDIO и Streamable HTTP в Desktop/CLI/IDE и общая конфигурация одного Codex host. После отдельного разрешения, проверенного пакета и явного init можно добавить только реальный путь локального launcher, его args/cwd и fixed fixture profile/member в Settings → MCP servers или `mcp_servers.<name>` в доверенной конфигурации, ограничить enabled_tools до двух, сохранить approvals. До этого — не изменять config, не устанавливать. Проверить discovery/list и точную установленную версию клиента; legacy-only 2025-11-25 против modern-only 2026-07-28 — UNSUPPORTED, не подменять. [MCP modern stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio), [version compatibility](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning).
- Source ZIP не plugin package: отсутствуют plugin.json/mcp.json, проверенная установка или workspace distribution. [Desktop-only publication](https://developers.openai.com/plugins/deploy/desktop-only) ограничена одобренными партнёрами; local setup не доказывает эту eligibility.
- [ChatGPT custom MCP](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt) документирует remote HTTPS либо Secure MCP Tunnel для eligible Business/Enterprise/Edu web и workspace permissions. Локальный STDIO сам по себе не доступен ChatGPT web/Dot и не подключает отдельные аккаунты. [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) требует runtime API key и существующих Platform/workspace permissions; запрещён при текущем no-key/no-new-access scope. Ни hosted URL, ни actual installed client, account/plan, extra cost, real provider work, automatic wake, MCP Events или независимая identity не проверены. Если поддерживаемый уже разрешённый маршрут не подтверждён, BLOCKED; не создавать endpoint/туннель, не покупать план, не делиться секретами и не повторять неизвестный внешний эффект.

Официальные источники проверены 24.12.2026 UTC. Сборка, установка, выполнение реального клиентского коннектора и native Python тест нового пакета здесь не заявляются: требуется отдельный проверяемый CI exact HEAD.
