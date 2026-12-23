# З4: скрининг очередей и проверка архитектуры

Дата выборки: 23 декабря 2026 года. Результат ограничен GitHub-индексом и указанной страницей; это не полный перечень и не рейтинг качества. Звёзды использовались для фильтра поиска, не для вывода о надёжности.

## Метод

GitHub Search Repositories, страница 1, до 100 карточек на запрос. Из прочитанных карточек использованы каноническое имя owner/repo и ветка по умолчанию. Отбор исключал архивы, требовал более 50 звёзд. Получены 274 попадания, после дедупликации по owner/repo — 253 проектов. Ответы могут измениться при повторном поиске. **Карточка не равна изученному исходному коду.** Девять первичных README прочитаны отдельно (фрагменты до 170 строк); не запускали и не нагрузочно тестировали эти сторонние продукты.

| Запрос | Получено |
|---|---:|
| [topic:task-queue archived:false stars:>50](https://github.com/search?type=repositories&q=topic%3Atask-queue%20archived%3Afalse%20stars%3A%3E50) | 60 |
| [topic:workflow-engine archived:false stars:>50](https://github.com/search?type=repositories&q=topic%3Aworkflow-engine%20archived%3Afalse%20stars%3A%3E50) | 100 |
| [topic:job-queue archived:false stars:>50](https://github.com/search?type=repositories&q=topic%3Ajob-queue%20archived%3Afalse%20stars%3A%3E50) | 62 |
| [topic:workflow-orchestration archived:false stars:>50](https://github.com/search?type=repositories&q=topic%3Aworkflow-orchestration%20archived%3Afalse%20stars%3A%3E50) | 52 |

## Девять первичных README: полезная идея и ограничение

Это выводы для требований З4, а не заявление о сертификации стороннего ПО. Ссылки `blob/…` ведут к веткам; для идентификации прочитанного материала указан Git blob SHA.

| Документ | Git blob SHA | Что применимо |
|---|---|---|
| [hibiken/asynq](https://github.com/hibiken/asynq/blob/master/README.md) | `c230f1f0362d0459b361457dba49fd75584fb526` | Очередь и асинхронные workers на Go + Redis. Полезна как пример явной политики повторов; добавляет отдельное хранилище. |
| [rq/rq](https://github.com/rq/rq/blob/master/README.md) | `a0c53dc3f27a3015c6720835f8fc6a854ffbc56d` | Python worker с Redis/Valkey. Удобный внешний вариант для нескольких машин, но очередь не обязана зависеть от брокера в локальной демонстрации. |
| [coleifer/huey](https://github.com/coleifer/huey/blob/master/README.rst) | `ec7a1bfff50748c4e7b93e837026840a56f3adc3` | Python-очередь с выбором SQLite/Redis и повторов. Ближайший по весу кандидат; всё равно нужна отдельная политика для уже начатой операции с неизвестным результатом. |
| [apache/airflow](https://github.com/apache/airflow/blob/main/README.md) | `c3ba5419ec12f7ae4bfe76bfa38dd5d7dd775844` | Планировщик и визуализация DAG. Сильный вариант для регулярных зависимых конвейеров; для одной локальной партии модель DAG необязательна. |
| [conductor-oss/conductor](https://github.com/conductor-oss/conductor/blob/main/README.md) | `f88b58c5ed220afcba087f90e5553b444e9bb3ca` | Долговечное исполнение многошаговых процессов. Сравнение для будущей координации нескольких служб, не обязательная зависимость. |
| [temporalio/temporal](https://github.com/temporalio/temporal/blob/main/README.md) | `d89e30ebb9863ea82c9203e1e696170ea9484af9` | Долговечные workflows и повторяемые activities. Восстановление оркестратора не доказывает ровно один внешний эффект. |
| [PrefectHQ/prefect](https://github.com/PrefectHQ/prefect/blob/main/README.md) | `95f2bfa8a02f6bf45ed4ee32e1db57dba73b035d` | Python flows, отслеживание прогонов и dashboard (self-hosted или cloud). Полезный ориентир для навигации по запускам и задачам. |
| [argoproj/argo-workflows](https://github.com/argoproj/argo-workflows/blob/main/README.md) | `3cd4ee13478c7f9b3f4ef7f80431fe57eedc3bf1` | Параллельные контейнерные jobs как Kubernetes CRD. Подходит для кластера, не обоснован как обязательный компонент локальной программы. |
| [hatchet-dev/hatchet](https://github.com/hatchet-dev/hatchet/blob/main/README.md) | `85e29a55b6a567d7bfc818f945f00b4359b3e54f` | Фоновые задачи, долговечные workflows, настраиваемые повторы. Полезен как пример раздельных политик выполнения и retry. |

## Выбор для v1 и условия отказа в приёмке

Для одного пользователя и синтетического теста на Linux достаточно SQLite и ограниченного пула обработчиков; отдельный брокер и кластер здесь усложняют установку. Это инженерный выбор для заданного масштаба, а не общий результат сравнения производительности. Число принятых задач не равно одновременному числу исполнителей. Лимит размера очереди не является денежным бюджетом. Ответ локальной фикстуры — не ответ внешней модели.

- Повтор запроса с теми же ID и входами не создаёт вторую партию; конфликт с другими параметрами отклоняется. После прерывания работа с неопределённым исходом не стартует повторно автоматически. [Рекомендации AWS по идемпотентности](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/), [ограничения гарантий Kubernetes Jobs](https://kubernetes.io/docs/concepts/workloads/controllers/job/).
- Параллелизм проверяется независимым счётчиком реально исполняющихся задач, а не только значением настройки. Состояние очереди и результаты сверяются по уникальным ID. [Пример bounded pending в Ray](https://docs.ray.io/en/latest/core/patterns/limit-pending-tasks.html), [гарантии транзакций SQLite](https://www.sqlite.org/lang_transaction.html).
- После cancel отменяются только не заявленные исполнителями работы; уже выполняющийся запрос нельзя выдавать за гарантированно неотправленный. Должна быть явная причина недоступности цели, без скрытой подмены. [RQ retries](https://python-rq.org/docs/exceptions/), [описание ACK и идемпотентности Celery](https://docs.celeryq.dev/en/stable/userguide/tasks.html).
- Доказательство интерфейса — Chromium открыл фактический dashboard, проверил видимые ID/счётчики и сформировал снимок. Картинка из шаблона, статический HTML без проверки или один PNG без сверки привязки данных не доказывают прохождение E2E. [Playwright assertions](https://playwright.dev/python/docs/test-assertions), [Playwright screenshots](https://playwright.dev/python/docs/screenshots).

## Все 253 имён из карточек (алфавитный порядок)

| Репозиторий | Попадание в запросы topic: |
|---|---|
| [acaloiaro/neoq](https://github.com/acaloiaro/neoq) | task-queue |
| [actumn/celery.node](https://github.com/actumn/celery.node) | task-queue, job-queue |
| [aelassas/wexflow](https://github.com/aelassas/wexflow) | workflow-engine |
| [agentgeex/agentgeex_core](https://github.com/agentgeex/agentgeex_core) | workflow-orchestration |
| [agungdwiprasetyo/backend-microservices](https://github.com/agungdwiprasetyo/backend-microservices) | task-queue |
| [aiidateam/aiida-core](https://github.com/aiidateam/aiida-core) | workflow-engine |
| [aikirun/aiki](https://github.com/aikirun/aiki) | workflow-orchestration |
| [aizuda/flowlong](https://github.com/aizuda/flowlong) | workflow-engine |
| [akira/exq](https://github.com/akira/exq) | job-queue |
| [akuity/awesome-argo](https://github.com/akuity/awesome-argo) | workflow-engine, workflow-orchestration |
| [alikon-art/DeterminFlow](https://github.com/alikon-art/DeterminFlow) | workflow-engine |
| [anorgan/QuTee](https://github.com/anorgan/QuTee) | job-queue |
| [apache/airflow](https://github.com/apache/airflow) | workflow-engine, workflow-orchestration |
| [apache/dolphinscheduler](https://github.com/apache/dolphinscheduler) | workflow-orchestration |
| [argoproj/argo-workflows](https://github.com/argoproj/argo-workflows) | workflow-engine |
| [arkoren/arkoren](https://github.com/arkoren/arkoren) | job-queue |
| [arvados/arvados](https://github.com/arvados/arvados) | workflow-engine |
| [astronomer/agents](https://github.com/astronomer/agents) | workflow-orchestration |
| [Automattic/kue](https://github.com/Automattic/kue) | job-queue |
| [avifenesh/glide-mq](https://github.com/avifenesh/glide-mq) | job-queue |
| [azkaban/azkaban](https://github.com/azkaban/azkaban) | workflow-engine |
| [barkain/claude-code-workflow-orchestration](https://github.com/barkain/claude-code-workflow-orchestration) | workflow-orchestration |
| [bee-queue/arena](https://github.com/bee-queue/arena) | job-queue |
| [bee-queue/bee-queue](https://github.com/bee-queue/bee-queue) | job-queue |
| [beita6969/FlowSteer](https://github.com/beita6969/FlowSteer) | workflow-orchestration |
| [BeOnAuto/runtime](https://github.com/BeOnAuto/runtime) | workflow-orchestration |
| [besley/Slickflow](https://github.com/besley/Slickflow) | workflow-engine |
| [bitleak/lmstfy](https://github.com/bitleak/lmstfy) | task-queue |
| [blackholll/loonflow](https://github.com/blackholll/loonflow) | workflow-engine |
| [bluejoe2008/openwebflow](https://github.com/bluejoe2008/openwebflow) | workflow-engine |
| [Budibase/budibase](https://github.com/Budibase/budibase) | workflow-engine |
| [bugthesystem/Disque.Net](https://github.com/bugthesystem/Disque.Net) | job-queue |
| [cadence-workflow/cadence-go-client](https://github.com/cadence-workflow/cadence-go-client) | task-queue |
| [cadence-workflow/cadence-java-client](https://github.com/cadence-workflow/cadence-java-client) | task-queue |
| [call518/MCP-Airflow-API](https://github.com/call518/MCP-Airflow-API) | workflow-orchestration |
| [camunda/camunda](https://github.com/camunda/camunda) | workflow-engine |
| [cantrepro/cppq](https://github.com/cantrepro/cppq) | task-queue |
| [catlog22/maestro-flow](https://github.com/catlog22/maestro-flow) | workflow-orchestration |
| [celery/Celery-Kubernetes-Operator](https://github.com/celery/Celery-Kubernetes-Operator) | task-queue |
| [choria-io/asyncjobs](https://github.com/choria-io/asyncjobs) | task-queue |
| [chris104957/django-carrot](https://github.com/chris104957/django-carrot) | task-queue |
| [cihga39871/JobSchedulers.jl](https://github.com/cihga39871/JobSchedulers.jl) | task-queue, job-queue |
| [cloudamqp/lavinmq](https://github.com/cloudamqp/lavinmq) | job-queue |
| [cnstark/gputasker](https://github.com/cnstark/gputasker) | task-queue |
| [codepr/tasq](https://github.com/codepr/tasq) | task-queue |
| [CodeSoul-co/Hypha](https://github.com/CodeSoul-co/Hypha) | workflow-engine |
| [coleam00/Archon](https://github.com/coleam00/Archon) | workflow-engine |
| [coleifer/huey](https://github.com/coleifer/huey) | task-queue |
| [commsor/titanoboa](https://github.com/commsor/titanoboa) | workflow-engine |
| [conductor-oss/conductor](https://github.com/conductor-oss/conductor) | workflow-engine |
| [cordum-io/cordum](https://github.com/cordum-io/cordum) | workflow-engine |
| [couler-proj/couler](https://github.com/couler-proj/couler) | workflow-engine |
| [cylc/cylc-flow](https://github.com/cylc/cylc-flow) | workflow-engine |
| [czelabueno/jai-workflow](https://github.com/czelabueno/jai-workflow) | workflow-orchestration |
| [dagucloud/dagu](https://github.com/dagucloud/dagu) | workflow-engine, workflow-orchestration |
| [dali-benothmen/woml](https://github.com/dali-benothmen/woml) | workflow-orchestration |
| [danielgerlag/conductor](https://github.com/danielgerlag/conductor) | workflow-engine |
| [danielgerlag/workflow-core](https://github.com/danielgerlag/workflow-core) | workflow-engine |
| [dapr/dapr](https://github.com/dapr/dapr) | workflow-engine, workflow-orchestration |
| [dapr/dapr-agents](https://github.com/dapr/dapr-agents) | workflow-orchestration |
| [dapr/docs](https://github.com/dapr/docs) | workflow-engine |
| [dapr/dotnet-sdk](https://github.com/dapr/dotnet-sdk) | workflow-engine |
| [dapr/go-sdk](https://github.com/dapr/go-sdk) | workflow-engine, workflow-orchestration |
| [dapr/quickstarts](https://github.com/dapr/quickstarts) | workflow-engine |
| [dariubs/awesome-workflow-automation](https://github.com/dariubs/awesome-workflow-automation) | workflow-engine |
| [DataTalksClub/mlops-zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp) | workflow-orchestration |
| [dbos-inc/dbos-transact-golang](https://github.com/dbos-inc/dbos-transact-golang) | workflow-engine |
| [dbos-inc/dbos-transact-java](https://github.com/dbos-inc/dbos-transact-java) | workflow-orchestration |
| [dbos-inc/dbos-transact-py](https://github.com/dbos-inc/dbos-transact-py) | workflow-engine |
| [dbos-inc/dbos-transact-rust](https://github.com/dbos-inc/dbos-transact-rust) | workflow-orchestration |
| [dbos-inc/dbos-transact-ts](https://github.com/dbos-inc/dbos-transact-ts) | workflow-engine |
| [devtron-labs/devtron](https://github.com/devtron-labs/devtron) | workflow-engine |
| [dexadata/dexaflow](https://github.com/dexadata/dexaflow) | workflow-orchestration |
| [django-commons/django-tasks-scheduler](https://github.com/django-commons/django-tasks-scheduler) | task-queue, job-queue |
| [django-q2/django-q2](https://github.com/django-q2/django-q2) | task-queue |
| [dtm-labs/dtm](https://github.com/dtm-labs/dtm) | workflow-engine |
| [DumbMachine/nq](https://github.com/DumbMachine/nq) | task-queue |
| [durable-workflow/workflow](https://github.com/durable-workflow/workflow) | workflow-engine |
| [dymmond/asyncmq](https://github.com/dymmond/asyncmq) | task-queue |
| [egeominotti/bunqueue](https://github.com/egeominotti/bunqueue) | job-queue |
| [ejhayes/bull-monitor](https://github.com/ejhayes/bull-monitor) | job-queue |
| [ergo-services/ergo](https://github.com/ergo-services/ergo) | workflow-engine |
| [EricTechPro/super-board](https://github.com/EricTechPro/super-board) | workflow-engine |
| [ethany14/Eregion-Job-Finding-Agent](https://github.com/ethany14/Eregion-Job-Finding-Agent) | workflow-orchestration |
| [Evvvvvvvan/XianYuSmart](https://github.com/Evvvvvvvan/XianYuSmart) | task-queue |
| [eXascaleInfolab/PyExPool](https://github.com/eXascaleInfolab/PyExPool) | task-queue |
| [faraflow/faraflow](https://github.com/faraflow/faraflow) | workflow-orchestration |
| [fieldryand/goflow](https://github.com/fieldryand/goflow) | workflow-engine |
| [flowable/flowable-engine](https://github.com/flowable/flowable-engine) | workflow-engine |
| [flytohub/flyto-core](https://github.com/flytohub/flyto-core) | workflow-engine |
| [formapro/pvm](https://github.com/formapro/pvm) | workflow-engine |
| [Freeeaky/fiber-job-system](https://github.com/Freeeaky/fiber-job-system) | job-queue |
| [furiko-io/furiko](https://github.com/furiko-io/furiko) | workflow-engine |
| [galaxyproject/galaxy](https://github.com/galaxyproject/galaxy) | workflow-engine |
| [Govind-Singh999/AgentForge-AI](https://github.com/Govind-Singh999/AgentForge-AI) | workflow-orchestration |
| [graphile/starter](https://github.com/graphile/starter) | job-queue |
| [graphile/worker](https://github.com/graphile/worker) | job-queue |
| [gresrun/jesque](https://github.com/gresrun/jesque) | job-queue |
| [growthxai/output](https://github.com/growthxai/output) | workflow-engine |
| [gustavoeenriquez/MakerAi](https://github.com/gustavoeenriquez/MakerAi) | workflow-orchestration |
| [GZX2211/dsh-Visual-Workflow](https://github.com/GZX2211/dsh-Visual-Workflow) | workflow-orchestration |
| [Haaaiawd/ANWS](https://github.com/Haaaiawd/ANWS) | workflow-orchestration |
| [hans-lizihan/bull-master](https://github.com/hans-lizihan/bull-master) | task-queue |
| [harshadmanglani/polaris](https://github.com/harshadmanglani/polaris) | workflow-orchestration |
| [hatchet-dev/hatchet](https://github.com/hatchet-dev/hatchet) | workflow-engine |
| [heggria/taskflow](https://github.com/heggria/taskflow) | workflow-orchestration |
| [hibiken/asynq](https://github.com/hibiken/asynq) | task-queue |
| [hofstadter-io/hof](https://github.com/hofstadter-io/hof) | workflow-engine |
| [humanmade/Cavalcade-Runner](https://github.com/humanmade/Cavalcade-Runner) | job-queue |
| [hyperonym/ratus](https://github.com/hyperonym/ratus) | task-queue |
| [iflytek/astron-agent](https://github.com/iflytek/astron-agent) | workflow-engine |
| [imixs/imixs-workflow](https://github.com/imixs/imixs-workflow) | workflow-engine |
| [imTigger/laravel-job-status](https://github.com/imTigger/laravel-job-status) | job-queue |
| [indeedeng/iwf](https://github.com/indeedeng/iwf) | workflow-engine |
| [infiniticio/infinitic](https://github.com/infiniticio/infinitic) | workflow-engine |
| [inngest/inngest](https://github.com/inngest/inngest) | workflow-engine |
| [inngest/inngest-js](https://github.com/inngest/inngest-js) | job-queue |
| [insitro/redun](https://github.com/insitro/redun) | workflow-engine |
| [ion-elgreco/rivers](https://github.com/ion-elgreco/rivers) | workflow-orchestration |
| [j-easy/easy-flows](https://github.com/j-easy/easy-flows) | workflow-engine |
| [j3ssie/osmedeus](https://github.com/j3ssie/osmedeus) | workflow-engine |
| [janbjorge/pgqueuer](https://github.com/janbjorge/pgqueuer) | task-queue, job-queue |
| [javrasya/django-river](https://github.com/javrasya/django-river) | workflow-engine |
| [jbexta/AgentPilot](https://github.com/jbexta/AgentPilot) | workflow-engine |
| [jgujerry/python-frameworks](https://github.com/jgujerry/python-frameworks) | task-queue |
| [Johnson-Durui/ApexCluster](https://github.com/Johnson-Durui/ApexCluster) | workflow-orchestration |
| [joowani/kq](https://github.com/joowani/kq) | job-queue |
| [JoseTomasTocino/yotaq](https://github.com/JoseTomasTocino/yotaq) | task-queue |
| [justplainstuff/plainjob](https://github.com/justplainstuff/plainjob) | task-queue, job-queue |
| [justrach/kew](https://github.com/justrach/kew) | task-queue |
| [justwrote/kjob](https://github.com/justwrote/kjob) | job-queue |
| [KelaoHu/dsh-lowtide](https://github.com/KelaoHu/dsh-lowtide) | task-queue |
| [keli-wen/cospan](https://github.com/keli-wen/cospan) | workflow-orchestration |
| [kirimatt/goncordia](https://github.com/kirimatt/goncordia) | task-queue, job-queue |
| [koudelka/honeydew](https://github.com/koudelka/honeydew) | job-queue |
| [kpconnell/laravel-jobwarden](https://github.com/kpconnell/laravel-jobwarden) | job-queue |
| [kureuil/batch-rs](https://github.com/kureuil/batch-rs) | task-queue |
| [ledgetech/lua-resty-qless](https://github.com/ledgetech/lua-resty-qless) | job-queue |
| [limenagent/prodagent](https://github.com/limenagent/prodagent) | workflow-orchestration |
| [lingjiuu/hermes-dynamic-workflows](https://github.com/lingjiuu/hermes-dynamic-workflows) | workflow-orchestration |
| [littlehorse-enterprises/littlehorse](https://github.com/littlehorse-enterprises/littlehorse) | workflow-engine |
| [loveleshsharma/gohive](https://github.com/loveleshsharma/gohive) | task-queue |
| [luispedro/jug](https://github.com/luispedro/jug) | workflow-engine |
| [lzjever/routilux](https://github.com/lzjever/routilux) | workflow-orchestration |
| [madmorett/bullpane](https://github.com/madmorett/bullpane) | job-queue |
| [maxcountryman/underway](https://github.com/maxcountryman/underway) | job-queue |
| [mher/flower](https://github.com/mher/flower) | task-queue |
| [microsoft/Forge](https://github.com/microsoft/Forge) | workflow-engine |
| [mikestefanello/backlite](https://github.com/mikestefanello/backlite) | task-queue, job-queue |
| [mission-liao/dingo](https://github.com/mission-liao/dingo) | task-queue |
| [mjhea0/flask-redis-queue](https://github.com/mjhea0/flask-redis-queue) | task-queue |
| [mojolicious/minion](https://github.com/mojolicious/minion) | job-queue |
| [mooxphp/jobs](https://github.com/mooxphp/jobs) | job-queue |
| [Netflix/maestro](https://github.com/Netflix/maestro) | workflow-engine, workflow-orchestration |
| [nextflow-io/nextflow](https://github.com/nextflow-io/nextflow) | workflow-engine |
| [NikolayS/PgQue](https://github.com/NikolayS/PgQue) | job-queue |
| [nimaltd/sequencer](https://github.com/nimaltd/sequencer) | task-queue |
| [nipy/nipype](https://github.com/nipy/nipype) | workflow-engine |
| [nitram509/lib-bpmn-engine](https://github.com/nitram509/lib-bpmn-engine) | workflow-engine |
| [nocobase/nocobase](https://github.com/nocobase/nocobase) | workflow-engine |
| [nvdv/atq](https://github.com/nvdv/atq) | task-queue |
| [obeli-sk/obelisk](https://github.com/obeli-sk/obelisk) | workflow-engine |
| [OpenNSWM-Lab/FAROS](https://github.com/OpenNSWM-Lab/FAROS) | workflow-orchestration |
| [openops-cloud/openops](https://github.com/openops-cloud/openops) | workflow-engine |
| [openworkflowdev/openworkflow](https://github.com/openworkflowdev/openworkflow) | workflow-engine |
| [operaton/operaton](https://github.com/operaton/operaton) | workflow-engine |
| [optimajet/WorkflowEngine.NET](https://github.com/optimajet/WorkflowEngine.NET) | workflow-engine |
| [OptimalBits/bull](https://github.com/OptimalBits/bull) | job-queue |
| [OrlojHQ/orloj](https://github.com/OrlojHQ/orloj) | workflow-orchestration |
| [ovh/utask](https://github.com/ovh/utask) | workflow-engine |
| [oxpull/django-ox](https://github.com/oxpull/django-ox) | task-queue |
| [p-ranav/psched](https://github.com/p-ranav/psched) | task-queue |
| [php-enqueue/enqueue-bundle](https://github.com/php-enqueue/enqueue-bundle) | job-queue |
| [php-enqueue/enqueue-dev](https://github.com/php-enqueue/enqueue-dev) | job-queue |
| [pipefunc/pipefunc](https://github.com/pipefunc/pipefunc) | workflow-engine |
| [pontusab/workbench](https://github.com/pontusab/workbench) | job-queue |
| [pracdata/awesome-open-source-data-engineering](https://github.com/pracdata/awesome-open-source-data-engineering) | workflow-engine |
| [pranavgupta1234/rqmonitor](https://github.com/pranavgupta1234/rqmonitor) | task-queue, job-queue |
| [prateekbhatt/node-job-queue](https://github.com/prateekbhatt/node-job-queue) | job-queue |
| [PrefectHQ/prefect](https://github.com/PrefectHQ/prefect) | workflow-engine |
| [procrastinate-org/procrastinate](https://github.com/procrastinate-org/procrastinate) | task-queue |
| [queen-mq/queen](https://github.com/queen-mq/queen) | job-queue |
| [QuintinShaw/pi-dynamic-workflows](https://github.com/QuintinShaw/pi-dynamic-workflows) | workflow-orchestration |
| [quirrel-dev/quirrel](https://github.com/quirrel-dev/quirrel) | task-queue |
| [r05323028/eyes](https://github.com/r05323028/eyes) | task-queue |
| [Rath-Team/OpenRath](https://github.com/Rath-Team/OpenRath) | workflow-orchestration |
| [realtux/dispenserd](https://github.com/realtux/dispenserd) | job-queue |
| [resque/resque](https://github.com/resque/resque) | job-queue |
| [restatedev/restate](https://github.com/restatedev/restate) | workflow-engine |
| [reugn/go-quartz](https://github.com/reugn/go-quartz) | job-queue |
| [risesoft-y9/WorkFlow-Engine](https://github.com/risesoft-y9/WorkFlow-Engine) | workflow-engine |
| [roboticforce/sugar](https://github.com/roboticforce/sugar) | task-queue |
| [rocketride-org/rocketride-server](https://github.com/rocketride-org/rocketride-server) | workflow-engine |
| [rq/django-rq](https://github.com/rq/django-rq) | task-queue, job-queue |
| [rq/rq](https://github.com/rq/rq) | task-queue, job-queue |
| [rulego/rulego](https://github.com/rulego/rulego) | workflow-engine |
| [runabol/tork](https://github.com/runabol/tork) | task-queue, workflow-engine, job-queue |
| [runlyio/core-dotnet](https://github.com/runlyio/core-dotnet) | job-queue |
| [s8sg/goflow](https://github.com/s8sg/goflow) | workflow-engine |
| [salihcantekin/ruvio](https://github.com/salihcantekin/ruvio) | job-queue |
| [saravanasai/goqueue](https://github.com/saravanasai/goqueue) | job-queue |
| [sartography/spiff-arena](https://github.com/sartography/spiff-arena) | workflow-orchestration |
| [saurabhnanda/odd-jobs](https://github.com/saurabhnanda/odd-jobs) | job-queue |
| [sbhooley/ainativelang](https://github.com/sbhooley/ainativelang) | workflow-engine |
| [scipipe/scipipe](https://github.com/scipipe/scipipe) | workflow-engine |
| [sheharyarn/que](https://github.com/sheharyarn/que) | job-queue |
| [ShiningRush/fastflow](https://github.com/ShiningRush/fastflow) | workflow-engine |
| [sidequestjs/sidequest](https://github.com/sidequestjs/sidequest) | job-queue |
| [SinapsisHub/sinapsis-hub](https://github.com/SinapsisHub/sinapsis-hub) | workflow-orchestration |
| [sipyourdrink-ltd/bernstein](https://github.com/sipyourdrink-ltd/bernstein) | workflow-orchestration |
| [skypilot-org/skypilot](https://github.com/skypilot-org/skypilot) | job-queue |
| [smithersai/smithers](https://github.com/smithersai/smithers) | workflow-engine |
| [somta/Juggle](https://github.com/somta/Juggle) | workflow-engine |
| [Southpaw-TACTIC/TACTIC](https://github.com/Southpaw-TACTIC/TACTIC) | workflow-engine |
| [svaloumas/valet](https://github.com/svaloumas/valet) | job-queue |
| [synergycodes/workflowbuilder](https://github.com/synergycodes/workflowbuilder) | workflow-engine, workflow-orchestration |
| [tastyware/streaq](https://github.com/tastyware/streaq) | task-queue |
| [temporalio/cli](https://github.com/temporalio/cli) | workflow-engine |
| [temporalio/sdk-go](https://github.com/temporalio/sdk-go) | workflow-engine |
| [temporalio/sdk-java](https://github.com/temporalio/sdk-java) | workflow-engine |
| [temporalio/sdk-php](https://github.com/temporalio/sdk-php) | workflow-engine |
| [temporalio/sdk-rust](https://github.com/temporalio/sdk-rust) | workflow-engine |
| [temporalio/temporal](https://github.com/temporalio/temporal) | workflow-engine |
| [Tencent/LoopForge](https://github.com/Tencent/LoopForge) | workflow-engine |
| [TencentBlueKing/bk-sops](https://github.com/TencentBlueKing/bk-sops) | workflow-engine |
| [terrytangyuan/awesome-kubeflow](https://github.com/terrytangyuan/awesome-kubeflow) | workflow-orchestration |
| [testdrivenio/fastapi-celery](https://github.com/testdrivenio/fastapi-celery) | task-queue |
| [testdrivenio/flask-celery](https://github.com/testdrivenio/flask-celery) | task-queue |
| [testdrivenio/simple-task-queue](https://github.com/testdrivenio/simple-task-queue) | task-queue |
| [the-open-engine/zeroshot](https://github.com/the-open-engine/zeroshot) | workflow-engine |
| [The-Pocket/PocketFlow](https://github.com/The-Pocket/PocketFlow) | workflow-orchestration |
| [the-wondersmith/celery-aio-pool](https://github.com/the-wondersmith/celery-aio-pool) | task-queue |
| [theycallmemac/odin](https://github.com/theycallmemac/odin) | workflow-engine |
| [thiagodmont/towerline](https://github.com/thiagodmont/towerline) | job-queue |
| [TkTech/chancy](https://github.com/TkTech/chancy) | task-queue |
| [tongxuanrui/ai-iteration-cockpit](https://github.com/tongxuanrui/ai-iteration-cockpit) | workflow-orchestration |
| [vduseev/raquel](https://github.com/vduseev/raquel) | task-queue, job-queue |
| [vercel/workflow](https://github.com/vercel/workflow) | workflow-engine |
| [viewflow/viewflow](https://github.com/viewflow/viewflow) | workflow-engine |
| [vintasoftware/celery-tasks-checklist](https://github.com/vintasoftware/celery-tasks-checklist) | task-queue |
| [vmihailenco/taskq](https://github.com/vmihailenco/taskq) | task-queue |
| [wakatime/wakaq](https://github.com/wakatime/wakaq) | task-queue, job-queue |
| [weyoss/redis-smq](https://github.com/weyoss/redis-smq) | task-queue |
| [windmill-labs/windmill](https://github.com/windmill-labs/windmill) | workflow-engine |
| [WWBN/AVideo-Encoder](https://github.com/WWBN/AVideo-Encoder) | job-queue |
| [xiyuan-fengyu/ppspider](https://github.com/xiyuan-fengyu/ppspider) | task-queue |
| [zapier/durable](https://github.com/zapier/durable) | workflow-orchestration |
| [zendev-sh/zenflow](https://github.com/zendev-sh/zenflow) | workflow-orchestration |
| [zepto-labs/scherry](https://github.com/zepto-labs/scherry) | job-queue |
| [zerodha/dungbeetle](https://github.com/zerodha/dungbeetle) | job-queue |
| [zetane/zetaforgedev](https://github.com/zetane/zetaforgedev) | workflow-orchestration |
| [zigflow/zigflow](https://github.com/zigflow/zigflow) | workflow-orchestration |
| [zjp1997720/codex-model-routing-team](https://github.com/zjp1997720/codex-model-routing-team) | workflow-orchestration |
