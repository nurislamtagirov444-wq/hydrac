# Z16 — фактический preflight Docker/MCP и безопасная альтернатива

Срез 23 декабря 2026 г. База `a9425976a10c505a42dac64701b9c2e5cb1f08fb`, дерево публичного Git REST `86bdf314b691a0cec44d1570e2bc7bf97d4503aa`. Отчёт не содержит частных идентификаторов, путей машины, учётных данных, списков приложений/переписок или персональной телеметрии.

## Проверка существующего Windows-хоста

Один ограниченный read-only запрос существующего разрешённого коннектора:

| Проверка | Наблюдение |
|---|---|
| ОС | Windows Server 2022 Standard, 10.0.20348, build 20348 |
| Docker CLI | `Get-Command docker` не вернул исполняемую команду |
| Службы | В проверенном списке `docker`, `com.docker.service`, `LxssManager`, `WslService` не найдены |
| WSL | Исполняемая команда присутствует, `wsl --status` завершился кодом 1 и справкой; работающая настроенная дистрибуция/WSL2 не доказана |
| Engine/MCP | Нет подтверждённого уже работающего совместимого Linux Engine; версия демона и `docker mcp --help` не запускались, так как CLI отсутствует |
| Граница | Никаких установок, запусков служб, скачивания образов, изменения защиты/прав/настроек, перезагрузок или облачного ПК |

Наличие команды WSL не подтверждает Linux Engine; отсутствие CLI в PATH не является исчерпывающим сканированием диска/сети. Не использовать непроверенные удалённые демоны или неподдерживаемые способы установки.

## Официальные источники Docker

1. [Windows FAQ](https://docs.docker.com/desktop/troubleshoot-and-support/faqs/windowsfaqs/): Docker Desktop не поддерживает Windows Server.
2. [Engine from binaries](https://docs.docker.com/engine/install/binaries/): нативный Windows Server daemon обслуживает Windows-контейнеры, не Linux-контейнеры; бинарный вариант не заменяет Desktop, не включает compose/buildx, не рекомендован как production-установка.
3. [MCP Gateway](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/): отдельный CLI-плагин при использовании Docker Engine вместо Desktop; Gateway управляет контейнерным запуском MCP серверов и профильным доступом. Сам бинарник CLI не является Docker Engine.
4. [CLI / profiles](https://docs.docker.com/ai/mcp-catalog-and-toolkit/cli/): профиль и выбранные серверы; аутентификация отдельно. Не передавать существующие провайдерские токены и не расширять доступ всем профилям.
5. [Docker Gateway repository](https://github.com/docker/mcp-gateway): официальная страница говорит, что репозиторий архивирован владельцем 17 декабря 2026 г.; GitHub REST `GET https://api.github.com/repos/docker/mcp-gateway` вернул `archived=true`, `disabled=false`, ветку main. [Releases](https://github.com/docker/mcp-gateway/releases) показывает v0.44.3 как prerelease; `/releases/latest` отвечает HTTP 404. Действующая документация всё ещё указывает на этот архив. Не считать архив поддерживаемым только по доступности документации.
6. [Docker Agent MCP tool](https://docs.docker.com/ai/docker-agent/tools/mcp/): другой официальный инструмент поддерживает удалённые и локальные MCP, но контейнерный режим в документации использует Gateway. Официальное объявление поддерживаемого самостоятельного преемника архивированного `docker/mcp-gateway` в проверенных источниках не найдено. Это ограниченный результат поиска, не утверждение, что таких проектов не существует. [Docker AI Governance](https://docs.docker.com/ai/mcp-catalog-and-toolkit/mcp-gateway/) обозначен как invite-only; не активировать ресурс без проверки права/стоимости.

## Пин для отдельного Linux QA, не для production

Официальный публичный REST запрос `https://api.github.com/repos/docker/mcp-gateway/releases/tags/v0.44.3` вернул:

- tag `v0.44.3`; prerelease TRUE, draft FALSE, опубликован 2026-10-26T18:57:04Z;
- [release asset](https://github.com/docker/mcp-gateway/releases/download/v0.44.3/docker-mcp-linux-amd64.tar.gz), `docker-mcp-linux-amd64.tar.gz`;
- размер 17 275 273 байта;
- digest из метаданных GitHub asset: `sha256:e4df4c2dcc013011519da70a546589d8db0c1461a0050070239339675cfca98c`.

Это заявленный digest из официального REST, не результат локального хэширования архива. Архив НЕ скачан и НЕ запускался на Windows. Отсутствие stable release, архивирование upstream и prerelease требуют fail-closed для реальной эксплуатации.

Если отдельно разрешён именно QA на уже используемом Linux GitHub Actions runner: один ограниченный job с закреплёнными действиями, `permissions: contents: read`, clean HOME/временный Docker CLI config, без секретов, токенов провайдеров, host-томов, socket-mount, сетевых серверов и образов. Скачать только точный HTTPS URL с ограничением времени/размера, сверить SHA256 и размер ДО распаковки/исполнения, проверить состав архива/тип файла, затем ограниченный `docker mcp version` или `docker mcp --help`. Не ставить в реальные профили; не запускать контейнеры, gateway listener, OAuth и неизвестный каталог. После скачивания запретить внешнюю сеть для процесса теста, если доступно; отсутствие возможности изоляции означает остановку QA. Показать фактический код выхода/версию, не использовать `latest` и не выдавать CLI smoke за работающий transport. В этом отчёте QA не запущен.

## Поддерживаемая частная альтернатива без Docker

1. Текущие проверенные SS-FX коннекторы / GitHub PR mailbox и loopback прототип сохраняются. Они не требуют установки Docker и не утверждают способность читать/управлять произвольным Dot.
2. Официальный Sites skill описывает Site-hosted MCP: декларация `capabilities: ["mcp"]` согласно точной схеме hosting manifest, stateless JSON-RPC endpoint `POST /mcp`, MCP 2026-07-28 (`server/discover`, `tools/list`, `tools/call`). Платформа проверяет аутентификацию и право просмотра Site; сервер дополнительно проверяет полномочия для каждой операции по подтверждённой Site-scoped identity. Поддержка профильного доступа и изоляции подтверждена документацией, не работающим развёртыванием.
3. При private publish такого Site может создаваться личный plugin; проверять доступность/установку read-only, не считать автоматическую установку/доступ для иных Dot подтверждёнными. Для cross-account нужны отдельные проверенные участники, явная разрешённая аудитория и owner-authorized tasks. Не менять существующий owner-private HQ и не открывать public endpoint.
4. Для хранения/очереди возможно D1 только если Site capability соответствующей платформы и стоимость/квоты проверены отдельно; документация не доказывает нулевую стоимость. Новая регистрация, D1, plugin и публикация в рамках preflight не выполнялись. Без такого разрешения — fixture/loopback и существующий GitHub канал.
5. [MCP security best practices 2026-07-28](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices): идентификация принципала сервером, привязка handle к пользователю, проверка аудитории и защищённый транспорт. Не пересылать пользовательские auth-токены в провайдеры/другие аккаунты.

## Результат

На существующем Windows Server **не подтверждён совместимый активный Docker Engine**. Архивированный Gateway — отдельный возможный строго изолированный prerelease QA, не production-установка и не доказательство доступности аккаунтов. Без Docker можно продолжать проверенными коннекторами и CI/loopback. Отдельная частная Site MCP интеграция требует явного согласования стоимости, аудитории, возможностей и проверенной реализации; без согласования ничего не создавать.
