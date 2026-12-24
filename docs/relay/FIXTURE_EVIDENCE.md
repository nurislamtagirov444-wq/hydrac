# Relay vNext: проверяемые результаты синтетических тестов

Состояние на момент прохождения трёх локальных этапов и первого нагрузочного теста (24.12.2026 UTC). Источник результатов: записи задач GitHub Actions, включая фактический SHA checkout, вывод unittest/нагрузочного теста и итоговый код процесса. Это не аттестация внешнего провайдера.

## Этап 1: RED → GREEN

| Проверка | Ревизия и журнал CI | Результат |
|---|---|---|
| RED: тесты до реализации | [23b3994](https://github.com/nurislamtagirov444-wq/hydrac/commit/23b3994bc5d722ff4b4deac1c8d4b697970ddca4), [run 51514860649 / job 159204671584](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51514860649/job/159204671584) | 54 теста: 45 ожидаемых падений из-за отсутствующих компонентов, 9 тестов модели безопасности прошли; exit 1 |
| GREEN: те же тесты с реализацией | [c3648e7](https://github.com/nurislamtagirov444-wq/hydrac/commit/c3648e779212a836392bc1b402c4500f4c733075), [run 51515155876 / job 159205625392](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51515155876/job/159205625392) | 54/54, 4.448 с, exit 0 |

GREEN включает 13 тестов SQLite Store, 12 авторизации, 8 политики уведомлений, 9 модели безопасности и 12 приёмочных тестов. Приёмочные сценарии проверяют локальную конкуренцию потоков и процессов, повторные запросы, повторное открытие той же БД после остановки процесса и 300 заданий на 17 синтетических исполнителей. Это отдельный набор новых тестов, не заявление о прохождении всей регрессии репозитория.

## Отдельная нагрузочная проверка SQLite Store

- Точная ревизия: [3290b8b](https://github.com/nurislamtagirov444-wq/hydrac/commit/3290b8b54bd2baba04a7480a54d728b6e3334e1f). [Run 51515490734 / job 159206702147](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51515490734/job/159206702147).
- GitHub Actions Ubuntu 24.04; команда: `python -u tests/relay_vnext_load.py --tasks 10000 --lanes 100 --parallelism 8` (в CI с внешним ограничением времени).
- Store в этой ревизии совпадает с GREEN по blob SHA `d5f7ddcb8465a9a2db4ab687b1fe4107edd01ae3`.
- Вывод `RELAY_VNEXT_LOAD_GATE`: exit 0, passed=true; job success.

| Измерение | Проверенный результат |
|---|---:|
| Основных синтетических заданий | 10 000 |
| Логических исполнителей; наблюдаемое перекрытие потоков | 100; 8 |
| Уникальных grants / задач / записей outbox | 10 000 / 10 000 / 10 000 |
| Принятых первых arm / отклонённых повторов arm | 10 000 / 10 000 |
| Повторных успешных arm / неожиданных ошибок | 0 / 0 |
| RELEASED / UNKNOWN / CONFLICT | 9 990 / 5 / 5 |
| Необратимо spent / held | 10 000 / 10 |
| Проверенных после повторного открытия снимков | 10 000 |
| Фактов в БД | 19 995 |
| Отдельных проверок доступности без arm | 100 (90 успешно востребованы и закрыты; 10 отклонены из-за held) |
| Итоговое число задач с учётом отдельных проверок | 10 100 |
| Время основных операций / перепроверки после открытия / всего | 67.326839 / 1.803005 / 69.532351 с |
| p95 времени обработки одного синтетического задания | 0.234870 с |

У каждой из 100 логических меток ровно 100 основных заданий. Распределение фиктивных подтверждений соответствует 5 000 C+E, 4 990 N+L, 5 C-only, 5 C+N. Проверены хэши подтверждений, сохранность снимков, счётчики outbox, целостность SQLite и внешние ключи. Реальные идентификаторы провайдеров, токены и учётные записи не использовались.

## Этап 2: отдельный RED → GREEN

[4c19a76](https://github.com/nurislamtagirov444-wq/hydrac/commit/4c19a767563a70b40e330779fdde2e11e3103dba), [run 51515646633 / job 159207205489](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51515646633/job/159207205489): 97 тестов, 43 ожидаемых падения из-за отсутствующих service / транзакционного outbox / примитивов транзакций; 54 ранее реализованных теста прошли. Exit 1.

GREEN: [32bc66b](https://github.com/nurislamtagirov444-wq/hydrac/commit/32bc66bbbed5699a1d371a8e99dc89f53b812416), [run 51516060520 / job 159208531890](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51516060520/job/159208531890): 97/97, 5.699 с, exit 0. Включает прежние 54 теста и 43 новых: 13 outbox, 15 service, 9 service KR, 6 unit of work. Это набор новых локальных fixture-тестов, не полная регрессия всего репозитория.

## Этап 3a: отдельный RED → GREEN

RED [19e5fa3](https://github.com/nurislamtagirov444-wq/hydrac/commit/19e5fa3fad8d479624d5e10049f1003b5172aab9), [run 51517358216 / job 159212743178](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51517358216/job/159212743178): 146 запущено, 32 failures + 12 errors, 102 прошли. Помимо отсутствующих компонентов воспроизведены дефекты D2: невозможность отзыва максимальной эпохи и неизменяемая неполная привязка без адаптера.

GREEN [9bb82ff](https://github.com/nurislamtagirov444-wq/hydrac/commit/9bb82ff81c1bebc21517e7d1330a1424ee5c90f7), [run 51517676487 / job 159213769896](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51517676487/job/159213769896): 146/146, 5.928 с, exit 0. Прежние 97 и 49 новых: 13 MCP фасад (3 локальных инструмента), 7 read-only recovery, 11 scoped inbox/whoami, 10 fixture results/verdicts, 3 authority rotation, 5 D2 regressions. Исторический профиль не менялся. Копия БД только для сверки с неизвестной свежестью. Вердикт имитатора не доказывает байты артефакта, реальный результат или прекращение операций.

## Этап 3b: расширенный локальный MCP-профиль

RED [590b62f](https://github.com/nurislamtagirov444-wq/hydrac/commit/590b62ffeafd7c92e974e3037d05c2f3aae4444a), [run 51518174080 / job 159215416876](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51518174080/job/159215416876): 154 теста, ровно 8 ожидаемых отказов отсутствующего расширенного профиля, 146 прошли.

GREEN [6ad5375](https://github.com/nurislamtagirov444-wq/hydrac/commit/6ad5375ad24e830321cbbf61bc577fc70188a629), [run 51518514609 / job 159216495940](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51518514609/job/159216495940): 154/154, 5.299 с. Опциональный явный профиль 7 локальных инструментов, сохранён исходный профиль 3 инструментов; нет public arm/receipt, реальных внешних вызовов или готового сетевого MCP endpoint.

## RELAY03 D4: реальные остановки дочерних процессов

[2f04ac6](https://github.com/nurislamtagirov444-wq/hydrac/commit/2f04ac60935c772336b332d889f8b5b48d5793be), [run 51518860598 / job 159217608860](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51518860598/job/159217608860): 157/157, 6.116 с; три новые проверки внешнего завершения собственного дочернего процесса до commit submit, до commit arm и после commit arm до ответа. Откат/блокировка/UNKNOWN подтверждены для той же локальной БД, не для реального провайдера или старой копии. Источник D4: [отчёт](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8022062198). Идёт отдельная историческая регрессия и проверка D3 локального интерфейса. Нагрузочная проверка выше относится только к зафиксированному SHA Store до этапа 2, не к интегрированному сетевому пути.

## Границы доказательства

- 100 меток = 100 логических исполнителей, а не 100 реальных агентов, аккаунтов или одновременно пишущих SQLite-процессов. Фактически восемь потоков, одна локальная БД и сериализованные записи. Длительности относятся к одному запуску, не являются гарантированной SLA.
- `arm` подтверждает локальный необратимый допуск, а не запуск модели; fixture-факты являются тестовыми входными данными, а не удалённой аттестацией. Вызовов провайдера в нагрузочном harness: 0. Доставка/пробуждение реальных Dots, авторизация у провайдеров, фактическая модель/режим, удалённое исполнение, остановка группы и distributed exactly-once не проверялись.
- RED/GREEN этапа 2 отдельно от GREEN этапа 1 и нагрузки. На ревизии нагрузки ещё не были реализованы транзакционное подключение авторизации, replay-учёта и неизменяемого payload outbox к Store; форматы идентификаторов различались. Локальные тесты второго этапа не являются подтверждением сетевой доставки. Поздний конфликт не отменяет ранее допущенный гипотетический внешний эффект; перед реальным пилотом необходимы независимые проверяемые удалённые receipts и подтверждённая поддержка выбранного интерфейса.

## Полная регрессия и экран Relay

Первый общий прогон [985602d](https://github.com/nurislamtagirov444-wq/hydrac/commit/985602d094458030bcea4cfdfaba67185bd263f8), [run 51519139924](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51519139924) отказал из-за повторного импорта top-level исторического test runner при multiprocessing spawn. Отдельный fixture gate прошёл. В новом regression workflow перенесены только новые Relay suites под стандартный guarded `python -m unittest`; ни один тест или историческое минимальное число не отключены.

На точном [42ff7dc](https://github.com/nurislamtagirov444-wq/hydrac/commit/42ff7dc947de1e7d3fab9ffdbe58a9e2e92735c8) общий [run 51519549021 / job 159219861240](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51519549021/job/159219861240) SUCCESS: 480 исторических Python + 42 дополнения LIVE-01 + 157 новых Relay Python = 679; 30 прежних Node + 7 preview Node = 37; итог 716 именованных тестов + 584 дополнительных сценария. Отдельный повтор [run 51519548928](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51519548928) 157/157. Исторический каталог hq/ и состав PWA сохранены. Новая демонстрационная панель в relay_preview/ использует только статическую синтетику, проверена настоящим Chromium на 1440×900, 390×844, 320×720: 3 сценария фильтрации, клавиатура, отсутствие горизонтального переполнения, отсутствие внешних ресурсов. [3 PNG Relay](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51519549021/artifacts/17740547933) · [6 PNG существующего HQ и PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51519549021/artifacts/17740743454). Автоматическая геометрия и реальные PNG проверены в CI; ручной просмотр самих PNG отдельно не подтверждён.

**Ограничение:** это завершённый локальный этап, не фактический доступ внешних аккаунтов. Vercel Boards был отдельно проверен D1 на синтетическом пилоте, но D2, D3, D4 сообщили, что соответствующие инструменты не доступны в их сессиях (RELAY04). Подключение пользовательских аккаунтов через новый частный сервис не верифицировано. G1 является контроллером, а не исполнительским агентом GitHub; прошлые результаты сохраняются.


## RELAY05: дополнительные реестры и интерфейс

На [6de4bbb](https://github.com/nurislamtagirov444-wq/hydrac/commit/6de4bbb809f1540f732b6cb7d5b4bf0a120bbf27) независимая регрессия [51521885090](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51521885090) SUCCESS: 522 прежних +188 Relay Python =710; 30 прежних +10 preview Node =40; всего 750 именованных +584 дополнительных сценария. [51521884939](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51521884939) подтвердил 188/188 Relay и 10/10 Node. D2/D4 27 новых тестов проверены, но реестры на этой ревизии являлись самостоятельными помощниками. [3 PNG](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51521885090/artifacts/17741793906), [6 PNG HQ](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51521885090/artifacts/17741873455).

## RELAY06: единый транзакционный защитный контур

RED [51523259162](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523259162) точный 62ed348: 190 обнаруженных тестов, 188 предыдущих прошли, два ожидаемых отсутствующих модуля. GREEN [de3d7d0](https://github.com/nurislamtagirov444-wq/hydrac/commit/de3d7d0e2645e5c6fea8b99db47bed375b190ed0), [51523472383](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523472383): 213/213 Python, 10/10 Node, D2 14 и D4 11 новых тестов. [Общий CI 51523472402](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523472402): 735 Python (522+213), 40 Node, 775 именованных +584 сценария. [3 PNG](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523472402/artifacts/17742453824), [6 PNG HQ и PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523472402/artifacts/17742921720).

На [04dcfda](https://github.com/nurislamtagirov444-wq/hydrac/commit/04dcfda2345718a81f88fa9cdbc083fda110ed9c), [51523638966](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523638966): совместные шесть сценариев BoundFixtureService + EvidenceGate прошли (219 из 229), десять ожидаемых отказов отсутствующего STDIO. Через фактический opt-in сервис проверены одна каноническая единица по псевдонимам и очередям, поздний PENDING перед arm, запрет после отзыва, независимый ресурс, rollback и запрет без gate. Ранее существовавший bare API не менялся; совместное использование с bound ledger запрещено. Принятые PENDING остаются блокировкой до отдельного доверенного редуктора; это не подтверждает реальную авторизацию, удалённое исполнение или живой счёт.

RED версии MCP: [3c00fc6](https://github.com/nurislamtagirov444-wq/hydrac/commit/3c00fc6bd83ba1d6345ffa6449907a9639a45b2d), [51523999040](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51523999040), 228/229, один ожидаемый отказ: в -32022 отсутствует requested. GREEN [799d65a](https://github.com/nurislamtagirov444-wq/hydrac/commit/799d65af1c3fe3490259175d2b8e554edaadf018), [51524303048](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51524303048), 229/229 Python и 10/10 preview Node; [полный CI 51524303008](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51524303008) 751 Python (522+229), 40 Node (30+10), всего 791 именованный +584 дополнительных сценария, Chromium три размера, [3 PNG](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51524303008/artifacts/17743585192), [6 PNG исторического HQ и PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51524303008/artifacts/17743330989). Новый ReadOnlyStdio работает на предоставленных локальным тестовым хостом двоичных потоках и точном fixture facade: только whoami/status; нет запуска сетевого сервера, OAuth, реального клиентского запуска Codex, аккаунтов, внешнего провайдера, событий, команд или claims. Capability профиля не равна реальному подключению. Расширение version error ограничено проверенным токеном, другие ответы не изменены. Реальное прохождение нескольких отдельных дочерних процессов и безопасная сверка PENDING остаются следующими локальными этапами.


## RELAY07: проверка реальных локальных трубок, границ и неизменяемого журнала

Тест D3 [1f45fa2](https://github.com/nurislamtagirov444-wq/hydrac/commit/1f45fa2bea748c62627c73c902013583522e4631), [51525237330](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525237330): 232/232 Relay Python, 3/3 новых теста настоящих дочерних процессов. Два фиксированных вымышленных субъекта на одной тестовой SQLite, отзыв разрешения в процессе, отказ доступа к чужой задаче, EOF/ограничение фрейма, отсутствие изменения бизнес-строк. Это не два реальных аккаунта и не отдельная ОС-идентичность.

D4 [аудит](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8023208711) выявил открытие защищённой базы через старый сервис при ошибочном выборе trusted host. RED [51525407386](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525407386) 235 методов, четыре ожидаемых отказа (READY/INIT/empty/view); D2 RED [51525537185](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525537185) 236 методов, четыре прежних отказа и один ожидаемый отсутствующий модуль resolution. GREEN [c2d7070](https://github.com/nurislamtagirov444-wq/hydrac/commit/c2d7070f3a8d5be258c9d3407c3052a9d14ff812) [51525740568](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525740568): 247/247 Relay; общий [51525740543](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525740543) 769 Python +40 Node =809 именованных+584 сценария. Старый FixtureService отказывает на метке bound до служебного DDL; тест намеренного повреждения использует только нижний доверенный тестовый API. D2 отдельный неизменяемый журнал принимает решение назначенного проверяющего об уже зарегистрированном синтетическом доказательстве, фиксирует карантин с исходными ID, не изменяет holds, state, facts или PENDING.

Дополнительный RED [3d52a20](https://github.com/nurislamtagirov444-wq/hydrac/commit/3d52a20fbb76ed6721b38eadfae671be71c5bcf9), [51525825618](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51525825618): 249 методов, четыре ожидаемых отказа отсутствующей/некорректной READY метки, 247 прежних прошли. GREEN [e3093fc](https://github.com/nurislamtagirov444-wq/hydrac/commit/e3093fc6c33590f6046d24b20cd0c08d4e2d8d4e), [51526133138](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51526133138) 252/252 Relay (11.161 с) +10/10 Node, включая независимую таблицу всех 32 множеств, 58 последовательностей, 155 промежуточных наборов до и после принятия; 3 named oracle tests. [Общий CI 51526132917](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51526132917): 774 Python (522+252), 40 Node (30+10), итог 814 именованных+584 дополнительных исторических сценария; Chromium 3 размера и [3 PNG](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51526132917/artifacts/17743712871), [6 PNG HQ/PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51526132917/artifacts/17743189999). 

Граница: старый trusted низкоуровневый Store остаётся локальным тестовым API; не выставлять его модели или в удалённый интерфейс. Новая защитная метка проверяется при каждой операции журнала, но это не аутентификация ОС/реального аккаунта. Даже предлагаемое RELEASED не является фактическим действием; PENDING остаётся блокировкой, реальный подтверждённый reducer/effective gate, удалённый доступ, транспорт OAuth и пробуждение не реализованы/не подтверждены. Состояние UNKNOWN и расход не сбрасываются из-за тайм-аута, отзыва или перезапуска.


## RELAY08: синтетическое атомарное применение, локальный запускаемый модуль

RED [53ceae6](https://github.com/nurislamtagirov444-wq/hydrac/commit/53ceae6e8f9c45724c1027c56669791103d763b4), [51527625905](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527625905): 252 прежних теста прошли, один ожидаемый отсутствующий launcher; combined [2505762](https://github.com/nurislamtagirov444-wq/hydrac/commit/2505762431e2af138a598c3f5f4de299adda5851), [51527725994](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527725994): 254 метода обнаружено, 252 прохода, два ожидаемых отсутствующих модуля. GREEN [4cd80e0](https://github.com/nurislamtagirov444-wq/hydrac/commit/4cd80e066011aa7ba745573c93b9ef5d729f2d0c), [51527871281](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527871281) 272/272 Relay Python (10.277с), 10/10 preview Node. [Общий CI 51527871204](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527871204) 794 Python(522+272) +40 Node (30+10)=834 именованных +584 дополнительных сценария, [3 PNG](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527871204/artifacts/17744318031), [6 PNG HQ/PWA](https://github.com/nurislamtagirov444-wq/hydrac/actions/runs/51527871204/artifacts/17743374088). 

D2 14/14 actual: `FixtureReconciler` применяет только полный, неизменный, согласованный synthetic CE/NL набор, pristine UNKNOWN/пустые facts, точный READY, текущего reviewer и исходную spent аренду, в одной транзакции. Отдельная batch-запись с exact membership, lineage и audit; оригинальные PENDING не изменены, новый конфликт/регистрация блокируют исторический повтор, SQL/outer rollback и независимый ресурс проверены. D4 [отдельный аудит](https://github.com/nurislamtagirov444-wq/hydrac/pull/4#issuecomment-8023562956) требует перед эффективной локальной следующей задачей перепроверять всю lineage, current set и sticky quarantine. **Синтетическое core RELEASED не является effective release:** текущий EvidenceGate всё ещё блокирует PENDING. Не задействовать для реальных провайдеров, копии БД или неподтверждённой остановки.

D3 6/6 actual local launcher: отдельная ранее не существующая тестовая папка, paired marker, no adopt foreign/marked copied file, canonical path, fixture-only scope, две read-only операции; фактические subprocess tests init/serve для A/B, запрет чужой базы, несовместимых аргументов, symlink/права POSIX, повреждённых marker/sidecar, oversized/EOF, без изменения бизнес-строк. Существующий конструктор способен на DDL при запуске, поэтому это локальный доверенный тестовый профиль, не hostile FS/identity security и не удалённый MCP сервер. Запуск в отдельно разрешённом test root из точного checkout: `python -B -m ssfx.relay_vnext.stdio_fixture_launcher init relay-readonly-fixture-v1 /absolute/relay-fixture-demo` (только новый root) затем `... serve relay-readonly-fixture-v1 /absolute/relay-fixture-demo worker-a`. CI подтвердил actual fixture subprocess, не установку на ПК владельца или в ChatGPT. Никаких платных вызовов, сетевых входов, реальных аккаунтов или автоматического пробуждения.
