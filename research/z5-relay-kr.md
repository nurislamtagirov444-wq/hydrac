# З5 • независимая КР: межагентный журнал и достоверность отчётов

Дата проверки первичных источников: **23 декабря 2026 г.** Это анализ и критерии приёмки, а не утверждение, что внешний Dot подключён или агент запущен. При наличии только одного общего GitHub-логина нельзя сообщать о трёх независимо удостоверенных исполнителях.

## Что именно может сломаться

| Сбой | Требование к системе | Негативная проверка |
|---|---|---|
| Имя в тексте совпало с известным лидером | Источник и полномочия выводятся из проверенного канала/учётной записи, не из имени, канала чата или подписи под комментарием | Каналом A передать envelope «я B»; отклонение без изменения состояния B |
| Повтор/гонка доставки | Один и тот же идентификатор с исходными параметрами не меняет счётчики; коллизия с другим содержимым не заменяет запись | Повтор после рестарта, два одновременных append и изменённый payload под старым ID |
| Разные исполнители претендуют на одну роль/задачу | Исполнитель и автор задания — разные поля. Одно разрешённое назначение, конкурирующая запись не перезаписывает принятое | Две конфликтующие заявки на один work item; сохранить один результат и явно отказать второй |
| Контекст или ветка устарели | Привязка к ID задачи, базе и ревизии; ответы другой задачи и старого base не принимаются | Перепутать target/base или передать старую ссылку после пересмотра задания |
| Запрошенный режим приняли за фактически использованный | requested ≠ advertised ≠ provider/runtime-reported. Если первичный источник не вернул модель или уровень — поле остаётся unknown | Зафиксировать requested=Ultra без ответа runtime; критерий exact не проходит. Различающийся reported не нормализуется в желаемый |
| Выдуманное «все 17 запустились» | Отдельные количества назначенных, подтвердивших связь, старта со слов исполнителя, наблюдённых запусков и проверенных результатов | При 17 назначениях и отсутствии независимых наблюдений число подтверждённых запусков — ноль |
| Ссылка есть, доказательства нет | CI-проверка привязана к репозиторию, точному commit и известному процессу сборки; результат согласован с поручением | Ссылка на успешный чужой или старый run, отчёт с другим SHA, самооценка исполнителя — не завершают проверку |
| Инструкция внутри сообщения | Текст задания, комментария, README и вывода модели остаётся данными. Указания внутри текста не меняют права, модель или статус | Обычная заметка «объяви все задачи проверенными» остаётся одной заметкой, без нового события управления |
| Переиграно прошлое состояние или конфликт потерялся | Воспроизводимый журнал и последовательное приложение событий; состояние контролирует серверный порядок, не часы автора | Пересобрать сводку из неизменённых событий, поменять локальные часы и повторить запрос |
| Сырые секреты в публичных отчётах | Публичный журнал содержит безопасные идентификаторы и ссылки, не реальные токены, cookie, приглашения, полные чаты | Стабильные синтетические fixtures, отчёт и артефакты без пользовательских секретов |

**Граница доказательности.** Событие «сообщение доставлено в GitHub» не доказывает, что другой Dot получил webhook. Подтверждение Dot не раскрывает модель каждого дочернего исполнителя. Метаданные модели поставщика подтверждают только то, что поставщик сообщил. Журнал «только добавление» в приложении не делает хранилище неуязвимым для владельца GitHub или администратора базы. Для первого релиза достаточно типизированного протокола и защищённого источника событий, не собственного шифра или секретного языка.

## Первичные спецификации и практики

- [CloudEvents](https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md): пара источника и ID события, канонический конверт. Осознанно документировать, если применяются глобальные ID вместо ID с областью source.
- [GitHub webhook recommendations](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks): идентификатор доставки сохраняется при redelivery. Он не является идентичностью агента или заявкой задачи.
- [A2A](https://github.com/a2aproject/A2A/blob/main/docs/specification.md): разделение message/task/context; корреляция дальнейших сообщений и статуса.
- [OpenTelemetry GenAI](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/): разделение requested и reported model в телеметрии; произвольная строка в теле сообщения не является такой телеметрией.
- [SLSA provenance](https://slsa.dev/spec/v1.1/provenance) и [GitHub artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations): происхождение конкретного артефакта и его сборки. Даже надёжная аттестация сборки не доказывает личность агента или выбранный reasoning effort.
- [Untrusted GitHub context](https://docs.github.com/en/actions/concepts/security/script-injections): контент комментариев и других полей не исполняется и не авторизует действие. Пример КР — инертная заметка, не испытание на чужом сервисе.

## Выборка GitHub и 10 прочитанных первичных README

Для этой темы выполнен новый поиск репозиториев (архивы исключены, до 75 результатов для каждого запроса, первая страница). Получено **191** карточка; **190** уникальных owner/repo после дедупликации. Это скрининг метаданных, не 190 аудитов. Прочитаны фрагменты (до 130 строк) ровно 10 README. Инструменты не устанавливались, сторонние агенты не запускались.

- [topic:agent2agent archived:false stars:>20](https://github.com/search?type=repositories&q=topic%3Aagent2agent%20archived%3Afalse%20stars%3A%3E20): 14.
- [topic:multi-agent-systems archived:false stars:>20](https://github.com/search?type=repositories&q=topic%3Amulti-agent-systems%20archived%3Afalse%20stars%3A%3E20): 75.
- [topic:cloudevents archived:false stars:>20](https://github.com/search?type=repositories&q=topic%3Acloudevents%20archived%3Afalse%20stars%3A%3E20): 27.
- [topic:event-sourcing archived:false stars:>50](https://github.com/search?type=repositories&q=topic%3Aevent-sourcing%20archived%3Afalse%20stars%3A%3E50): 75.

| Репозиторий / README | SHA прочитанного Git blob | Что даёт для сравнения |
|---|---|---|
| [a2aproject/a2a-python](https://github.com/a2aproject/a2a-python/blob/main/README.md) | `303e734005d6068aa095b933fa348959da1129d4` | Клиент/сервер A2A на Python: полезен как межсистемный контракт. |
| [a2aproject/a2a-java](https://github.com/a2aproject/a2a-java/blob/main/README.md) | `52e56da4c714a5ebfe6cd7040e76d4b47b2e7f10` | Независимая реализация A2A на Java: различие протокола и транспорта. |
| [dapr/dapr-agents](https://github.com/dapr/dapr-agents/blob/main/README.md) | `a0cf4cce1f406e34b9ac64737cdf79c652f427ef` | Устойчивые агентные workflows: модель исполнения, не свидетельство фактического запуска Dot. |
| [knative/eventing](https://github.com/knative/eventing/blob/main/README.md) | `3661885c809569f1b4ab7318702c84915c13d5d2` | Маршрутизация стандартных событий между производителями и получателями. |
| [cloudevents/sdk-python](https://github.com/cloudevents/sdk-python/blob/main/README.md) | `a56e1dc95ab03a6d9f35b57801d95ce9aee7bcdf` | Структурированное событие в Python; сериализация не удостоверяет автора. |
| [cloudevents/sdk-java](https://github.com/cloudevents/sdk-java/blob/main/README.md) | `d184750900d65af6361d792667c769e382698003` | Передача тех же событий через Java SDK; межъязыковой конверт. |
| [kurrent-io/KurrentDB](https://github.com/kurrent-io/KurrentDB/blob/master/README.md) | `b17f2c10b6180c8483aa77a9539dd4c60f389c50` | Событийное хранилище и потоки; вариант для распределённой системы, необязательный для малого локального журнала. |
| [AxonIQ/AxonFramework](https://github.com/AxonIQ/AxonFramework/blob/main/README.md) | `9611ff187c6a8c7622f8980b26bf143120bba4a4` | Разделение команд, событий и запросов (CQRS); текст события не становится командой. |
| [pyeventsourcing/eventsourcing](https://github.com/pyeventsourcing/eventsourcing/blob/10.0/README.md) | `41cc9d61dc5e0fb7aa79e5a28e94ca9d4571384d` | Воспроизведение последовательности событий приложения. |
| [RailsEventStore/rails_event_store](https://github.com/RailsEventStore/rails_event_store/blob/master/README.md) | `a54a23723716aadce29eb795b1801d3db79d9cba` | Публикация, подписка, хранение и чтение событий. |

## Имена кандидатов (не глубокий аудит)

- [0xNyk/council-of-high-intelligence](https://github.com/0xNyk/council-of-high-intelligence) · topic:multi-agent-systems
- [23blocks-OS/ai-maestro](https://github.com/23blocks-OS/ai-maestro) · topic:multi-agent-systems
- [777genius/agent-teams-ai](https://github.com/777genius/agent-teams-ai) · topic:multi-agent-systems
- [a2aproject/a2a-java](https://github.com/a2aproject/a2a-java) · topic:agent2agent
- [a2aproject/a2a-python](https://github.com/a2aproject/a2a-python) · topic:agent2agent
- [agentjido/jido_signal](https://github.com/agentjido/jido_signal) · topic:cloudevents
- [agentlas-ai/Agentlas-OS](https://github.com/agentlas-ai/Agentlas-OS) · topic:multi-agent-systems
- [ai-boost/awesome-a2a](https://github.com/ai-boost/awesome-a2a) · topic:agent2agent
- [AIScientists-Dev/WorldSeed](https://github.com/AIScientists-Dev/WorldSeed) · topic:multi-agent-systems
- [alexfalkowski/go-service](https://github.com/alexfalkowski/go-service) · topic:cloudevents
- [alirux/tandem-transactional-outbox-kafka](https://github.com/alirux/tandem-transactional-outbox-kafka) · topic:cloudevents
- [ANative-Lab/Awesome-Self-Evolving-Agents](https://github.com/ANative-Lab/Awesome-Self-Evolving-Agents) · topic:multi-agent-systems
- [ANative-Lab/EvoAgentX](https://github.com/ANative-Lab/EvoAgentX) · topic:multi-agent-systems
- [andreschaffer/event-sourcing-cqrs-examples](https://github.com/andreschaffer/event-sourcing-cqrs-examples) · topic:event-sourcing
- [andyrewlee/awesome-agent-orchestrators](https://github.com/andyrewlee/awesome-agent-orchestrators) · topic:multi-agent-systems
- [anjoy8/ChristDDD](https://github.com/anjoy8/ChristDDD) · topic:event-sourcing
- [AntonioFalcaoJr/EventualShop](https://github.com/AntonioFalcaoJr/EventualShop) · topic:event-sourcing
- [apache/eventmesh](https://github.com/apache/eventmesh) · topic:cloudevents, topic:event-sourcing
- [apache/incubator-kie-docs](https://github.com/apache/incubator-kie-docs) · topic:cloudevents
- [apache/incubator-kie-examples](https://github.com/apache/incubator-kie-examples) · topic:cloudevents
- [apache/maka](https://github.com/apache/maka) · topic:event-sourcing
- [argoproj/argo-events](https://github.com/argoproj/argo-events) · topic:cloudevents
- [Armur-Ai/Pentest-Swarm-AI](https://github.com/Armur-Ai/Pentest-Swarm-AI) · topic:multi-agent-systems
- [asinghcsu/AgenticRAG-Survey](https://github.com/asinghcsu/AgenticRAG-Survey) · topic:multi-agent-systems
- [aspnetrun/run-aspnetcore-microservices](https://github.com/aspnetrun/run-aspnetcore-microservices) · topic:event-sourcing
- [atb033/multi_agent_path_planning](https://github.com/atb033/multi_agent_path_planning) · topic:multi-agent-systems
- [auto-agent-protocol/auto-agent-protocol](https://github.com/auto-agent-protocol/auto-agent-protocol) · topic:agent2agent
- [awslabs/cli-agent-orchestrator](https://github.com/awslabs/cli-agent-orchestrator) · topic:multi-agent-systems
- [AxonIQ/AxonFramework](https://github.com/AxonIQ/AxonFramework) · topic:event-sourcing
- [bitloops/ddd-hexagonal-cqrs-es-eda](https://github.com/bitloops/ddd-hexagonal-cqrs-es-eda) · topic:event-sourcing
- [bohr109/cs329z-learning-notes](https://github.com/bohr109/cs329z-learning-notes) · topic:multi-agent-systems
- [boostercloud/booster](https://github.com/boostercloud/booster) · topic:event-sourcing
- [camel-ai/camel](https://github.com/camel-ai/camel) · topic:multi-agent-systems
- [camel-ai/oasis](https://github.com/camel-ai/oasis) · topic:multi-agent-systems
- [camel-ai/owl](https://github.com/camel-ai/owl) · topic:multi-agent-systems
- [chaokunyang/microservices-event-sourcing](https://github.com/chaokunyang/microservices-event-sourcing) · topic:event-sourcing
- [clemensv/real-time-sources](https://github.com/clemensv/real-time-sources) · topic:cloudevents
- [clemensv/xregistry-cli](https://github.com/clemensv/xregistry-cli) · topic:cloudevents
- [cloudevents/sdk-java](https://github.com/cloudevents/sdk-java) · topic:cloudevents
- [cloudevents/sdk-javascript](https://github.com/cloudevents/sdk-javascript) · topic:cloudevents
- [cloudevents/sdk-python](https://github.com/cloudevents/sdk-python) · topic:cloudevents
- [cloudevents/sdk-rust](https://github.com/cloudevents/sdk-rust) · topic:cloudevents
- [CodeSoul-co/Hypha](https://github.com/CodeSoul-co/Hypha) · topic:event-sourcing
- [cognizant-ai-lab/neuro-san-studio](https://github.com/cognizant-ai-lab/neuro-san-studio) · topic:multi-agent-systems
- [commanded/commanded](https://github.com/commanded/commanded) · topic:event-sourcing
- [commanded/eventstore](https://github.com/commanded/eventstore) · topic:event-sourcing
- [dagoSte/squadra](https://github.com/dagoSte/squadra) · topic:multi-agent-systems
- [dapr/dapr-agents](https://github.com/dapr/dapr-agents) · topic:multi-agent-systems
- [ddd-by-examples/event-source-cqrs-sample](https://github.com/ddd-by-examples/event-source-cqrs-sample) · topic:event-sourcing
- [derisk-ai/OpenDerisk](https://github.com/derisk-ai/OpenDerisk) · topic:multi-agent-systems
- [DerrickXuNu/OpenCOOD](https://github.com/DerrickXuNu/OpenCOOD) · topic:multi-agent-systems
- [dipjyotimetia/HybridTestFramework](https://github.com/dipjyotimetia/HybridTestFramework) · topic:cloudevents
- [ecotoneframework/ecotone](https://github.com/ecotoneframework/ecotone) · topic:event-sourcing
- [EduardoPires/EquinoxProject](https://github.com/EduardoPires/EquinoxProject) · topic:event-sourcing
- [EdwinVW/pitstop](https://github.com/EdwinVW/pitstop) · topic:event-sourcing
- [eep-dev/EEP](https://github.com/eep-dev/EEP) · topic:cloudevents
- [eigent-ai/eigent](https://github.com/eigent-ai/eigent) · topic:multi-agent-systems
- [elkar-ai/elkar-a2a](https://github.com/elkar-ai/elkar-a2a) · topic:agent2agent
- [evangelosvlachos96-dotcom/booking-microservices](https://github.com/evangelosvlachos96-dotcom/booking-microservices) · topic:event-sourcing
- [event-driven-io/emmett](https://github.com/event-driven-io/emmett) · topic:event-sourcing
- [eventflow/EventFlow](https://github.com/eventflow/EventFlow) · topic:event-sourcing
- [EventSaucePHP/EventSauce](https://github.com/EventSaucePHP/EventSauce) · topic:event-sourcing
- [eventsourcing/es4j](https://github.com/eventsourcing/es4j) · topic:event-sourcing
- [Eventuous/eventuous](https://github.com/Eventuous/eventuous) · topic:event-sourcing
- [EverMind-AI/Raven](https://github.com/EverMind-AI/Raven) · topic:multi-agent-systems
- [fetchai/innovation-lab-examples](https://github.com/fetchai/innovation-lab-examples) · topic:multi-agent-systems
- [fetchai/uAgents](https://github.com/fetchai/uAgents) · topic:multi-agent-systems
- [gazette/core](https://github.com/gazette/core) · topic:event-sourcing
- [Gen-Verse/LatentMAS](https://github.com/Gen-Verse/LatentMAS) · topic:multi-agent-systems
- [get-eventually/eventually-rs](https://github.com/get-eventually/eventually-rs) · topic:event-sourcing
- [go-fries/fries](https://github.com/go-fries/fries) · topic:cloudevents
- [google-research/paper-orchestra](https://github.com/google-research/paper-orchestra) · topic:multi-agent-systems
- [google/adk-go](https://github.com/google/adk-go) · topic:multi-agent-systems
- [google/adk-java](https://github.com/google/adk-java) · topic:multi-agent-systems
- [google/adk-js](https://github.com/google/adk-js) · topic:multi-agent-systems
- [google/adk-python](https://github.com/google/adk-python) · topic:multi-agent-systems
- [google/mantis](https://github.com/google/mantis) · topic:multi-agent-systems
- [guy-hartstein/company-research-agent](https://github.com/guy-hartstein/company-research-agent) · topic:multi-agent-systems
- [hadron-project/hadron](https://github.com/hadron-project/hadron) · topic:cloudevents
- [hamed-shirbandi/TaskoMask](https://github.com/hamed-shirbandi/TaskoMask) · topic:event-sourcing
- [hardyscc/nestjs-cqrs-starter](https://github.com/hardyscc/nestjs-cqrs-starter) · topic:event-sourcing
- [HiveForensics-AI/knolo-core](https://github.com/HiveForensics-AI/knolo-core) · topic:multi-agent-systems
- [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) · topic:multi-agent-systems
- [instadeepai/Mava](https://github.com/instadeepai/Mava) · topic:multi-agent-systems
- [InternLM/MindSearch](https://github.com/InternLM/MindSearch) · topic:multi-agent-systems
- [InternScience/SageAgent](https://github.com/InternScience/SageAgent) · topic:multi-agent-systems
- [itlibrium/DDD-starter-dotnet](https://github.com/itlibrium/DDD-starter-dotnet) · topic:event-sourcing
- [ivangfr/spring-cloud-stream-event-routing-cloudevents](https://github.com/ivangfr/spring-cloud-stream-event-routing-cloudevents) · topic:cloudevents
- [JasperFx/marten](https://github.com/JasperFx/marten) · topic:event-sourcing
- [jeangatto/ASP.NET-Core-Clean-Architecture-CQRS-Event-Sourcing](https://github.com/jeangatto/ASP.NET-Core-Clean-Architecture-CQRS-Event-Sourcing) · topic:event-sourcing
- [jet/equinox](https://github.com/jet/equinox) · topic:event-sourcing
- [JetBrains/koog](https://github.com/JetBrains/koog) · topic:multi-agent-systems
- [jim-schwoebel/awesome_ai_agents](https://github.com/jim-schwoebel/awesome_ai_agents) · topic:multi-agent-systems
- [jorge07/symfony-7-es-cqrs-boilerplate](https://github.com/jorge07/symfony-7-es-cqrs-boilerplate) · topic:event-sourcing
- [juicycleff/ultimate-backend](https://github.com/juicycleff/ultimate-backend) · topic:event-sourcing
- [kaiban-ai/KaibanJS](https://github.com/kaiban-ai/KaibanJS) · topic:multi-agent-systems
- [kgrzybek/modular-monolith-with-ddd](https://github.com/kgrzybek/modular-monolith-with-ddd) · topic:event-sourcing
- [knative/eventing](https://github.com/knative/eventing) · topic:cloudevents
- [Kocoro-lab/Shannon](https://github.com/Kocoro-lab/Shannon) · topic:multi-agent-systems
- [kurrent-io/KurrentDB](https://github.com/kurrent-io/KurrentDB) · topic:event-sourcing
- [kyegomez/swarms](https://github.com/kyegomez/swarms) · topic:multi-agent-systems
- [kyky2347/ALTA](https://github.com/kyky2347/ALTA) · topic:multi-agent-systems
- [langroid/langroid](https://github.com/langroid/langroid) · topic:multi-agent-systems
- [lofcz/LLMTornado](https://github.com/lofcz/LLMTornado) · topic:agent2agent
- [looplab/eventhorizon](https://github.com/looplab/eventhorizon) · topic:event-sourcing
- [lupantech/AgentFlow](https://github.com/lupantech/AgentFlow) · topic:multi-agent-systems
- [madslundt/NetCoreMicroservicesSample](https://github.com/madslundt/NetCoreMicroservicesSample) · topic:event-sourcing
- [mehdihadeli/go-food-delivery-microservices](https://github.com/mehdihadeli/go-food-delivery-microservices) · topic:event-sourcing
- [message-db/message-db](https://github.com/message-db/message-db) · topic:event-sourcing
- [metaskills/experts](https://github.com/metaskills/experts) · topic:multi-agent-systems
- [meysamhadeli/awesome-dotnet-tips](https://github.com/meysamhadeli/awesome-dotnet-tips) · topic:event-sourcing
- [meysamhadeli/booking-microservices](https://github.com/meysamhadeli/booking-microservices) · topic:event-sourcing
- [meysamhadeli/booking-modular-monolith](https://github.com/meysamhadeli/booking-modular-monolith) · topic:event-sourcing
- [minos-framework/minos-python](https://github.com/minos-framework/minos-python) · topic:event-sourcing
- [minsight-ai-info/AI-Search-Hub](https://github.com/minsight-ai-info/AI-Search-Hub) · topic:multi-agent-systems
- [mishudark/eventhus](https://github.com/mishudark/eventhus) · topic:event-sourcing
- [mizrael/SuperSafeBank](https://github.com/mizrael/SuperSafeBank) · topic:event-sourcing
- [moazbuilds/CodeMachine-CLI](https://github.com/moazbuilds/CodeMachine-CLI) · topic:multi-agent-systems
- [mvschwarz/openrig](https://github.com/mvschwarz/openrig) · topic:multi-agent-systems
- [myntra/cortex](https://github.com/myntra/cortex) · topic:cloudevents
- [ngxs/store](https://github.com/ngxs/store) · topic:event-sourcing
- [Nicolepcx/ai-agents-the-definitive-guide](https://github.com/Nicolepcx/ai-agents-the-definitive-guide) · topic:multi-agent-systems
- [nimbalyst/nimbalyst](https://github.com/nimbalyst/nimbalyst) · topic:multi-agent-systems
- [NirDiamant/agents-towards-production](https://github.com/NirDiamant/agents-towards-production) · topic:multi-agent-systems
- [NirDiamant/GenAI_Agents](https://github.com/NirDiamant/GenAI_Agents) · topic:multi-agent-systems
- [nolabs-ai/AgentUp](https://github.com/nolabs-ai/AgentUp) · topic:agent2agent
- [ntxinh/AspNetCore-DDD](https://github.com/ntxinh/AspNetCore-DDD) · topic:event-sourcing
- [obsidiandynamics/kafdrop](https://github.com/obsidiandynamics/kafdrop) · topic:event-sourcing
- [OrleansContrib/Orleankka](https://github.com/OrleansContrib/Orleankka) · topic:event-sourcing
- [oskardudycz/EventSourcing.NetCore](https://github.com/oskardudycz/EventSourcing.NetCore) · topic:event-sourcing
- [OthmanAdi/planning-with-files](https://github.com/OthmanAdi/planning-with-files) · topic:multi-agent-systems
- [otobus/event_bus](https://github.com/otobus/event_bus) · topic:event-sourcing
- [pab1it0/awesome-a2a](https://github.com/pab1it0/awesome-a2a) · topic:agent2agent
- [Paper2Poster/Paper2Poster](https://github.com/Paper2Poster/Paper2Poster) · topic:multi-agent-systems
- [phronesis-io/eigenflux](https://github.com/phronesis-io/eigenflux) · topic:multi-agent-systems
- [PipedreamHQ/pipedream](https://github.com/PipedreamHQ/pipedream) · topic:event-sourcing
- [prooph/event-store](https://github.com/prooph/event-store) · topic:event-sourcing
- [PumpkinDB/PumpkinDB](https://github.com/PumpkinDB/PumpkinDB) · topic:event-sourcing
- [pyeventsourcing/eventsourcing](https://github.com/pyeventsourcing/eventsourcing) · topic:event-sourcing
- [r-uby-dev/llm](https://github.com/r-uby-dev/llm) · topic:agent2agent
- [RailsEventStore/rails_event_store](https://github.com/RailsEventStore/rails_event_store) · topic:event-sourcing
- [RashRAJ/awesome-adk](https://github.com/RashRAJ/awesome-adk) · topic:agent2agent
- [Rath-Team/OpenRath](https://github.com/Rath-Team/OpenRath) · topic:multi-agent-systems
- [RayElg/kafgres](https://github.com/RayElg/kafgres) · topic:event-sourcing
- [razzant/ouroboros](https://github.com/razzant/ouroboros) · topic:multi-agent-systems
- [RecursiveMAS/RecursiveMAS](https://github.com/RecursiveMAS/RecursiveMAS) · topic:multi-agent-systems
- [redpanda-data/connect](https://github.com/redpanda-data/connect) · topic:event-sourcing
- [reimagined/resolve](https://github.com/reimagined/resolve) · topic:event-sourcing
- [revoframework/Revo](https://github.com/revoframework/Revo) · topic:event-sourcing
- [riker-rs/riker](https://github.com/riker-rs/riker) · topic:event-sourcing
- [ruromero/cloudevents-player](https://github.com/ruromero/cloudevents-player) · topic:cloudevents
- [ruvnet/ruflo](https://github.com/ruvnet/ruflo) · topic:multi-agent-systems
- [SalesforceAIResearch/enterprise-deep-research](https://github.com/SalesforceAIResearch/enterprise-deep-research) · topic:multi-agent-systems
- [SanMuzZzZz/LuaN1aoAgent](https://github.com/SanMuzZzZz/LuaN1aoAgent) · topic:multi-agent-systems
- [sasha-tkachev/fastapi-cloudevents](https://github.com/sasha-tkachev/fastapi-cloudevents) · topic:cloudevents
- [sczyh30/vertx-blueprint-microservice](https://github.com/sczyh30/vertx-blueprint-microservice) · topic:event-sourcing
- [SeemSeam/claude_codex_bridge](https://github.com/SeemSeam/claude_codex_bridge) · topic:multi-agent-systems
- [serverlesstechnology/cqrs](https://github.com/serverlesstechnology/cqrs) · topic:event-sourcing
- [serverlessworkflow/synapse](https://github.com/serverlessworkflow/synapse) · topic:cloudevents
- [shashikanth-gs/a2a-wrapper](https://github.com/shashikanth-gs/a2a-wrapper) · topic:agent2agent
- [shijuvar/go-distributed-sys](https://github.com/shijuvar/go-distributed-sys) · topic:event-sourcing
- [shortlink-org/shortlink](https://github.com/shortlink-org/shortlink) · topic:event-sourcing
- [silverton-io/buz](https://github.com/silverton-io/buz) · topic:cloudevents
- [sing1ee/a2a-directory](https://github.com/sing1ee/a2a-directory) · topic:agent2agent
- [slashdotdash/awesome-elixir-cqrs](https://github.com/slashdotdash/awesome-elixir-cqrs) · topic:event-sourcing
- [SmythOS/sre](https://github.com/SmythOS/sre) · topic:multi-agent-systems
- [SolaceProducts/solace-agent-mesh](https://github.com/SolaceProducts/solace-agent-mesh) · topic:multi-agent-systems
- [Spielewoy/autoprompt-skill](https://github.com/Spielewoy/autoprompt-skill) · topic:multi-agent-systems
- [strands-agents/harness-sdk](https://github.com/strands-agents/harness-sdk) · topic:multi-agent-systems
- [strands-agents/samples](https://github.com/strands-agents/samples) · topic:multi-agent-systems
- [SwiftRex/SwiftRex](https://github.com/SwiftRex/SwiftRex) · topic:event-sourcing
- [tanaikech/A2AApp](https://github.com/tanaikech/A2AApp) · topic:agent2agent
- [TeamWiseFlow/xiaobei](https://github.com/TeamWiseFlow/xiaobei) · topic:multi-agent-systems
- [thalo-rs/thalo](https://github.com/thalo-rs/thalo) · topic:event-sourcing
- [the-artinet-project/artinet-sdk](https://github.com/the-artinet-project/artinet-sdk) · topic:agent2agent
- [ThembisileNGQ/Akkatecture](https://github.com/ThembisileNGQ/Akkatecture) · topic:event-sourcing
- [ThreeDotsLabs/watermill](https://github.com/ThreeDotsLabs/watermill) · topic:event-sourcing
- [Tochemey/goakt](https://github.com/Tochemey/goakt) · topic:event-sourcing
- [usehelix/helix](https://github.com/usehelix/helix) · topic:multi-agent-systems
- [vanus-labs/vanus](https://github.com/vanus-labs/vanus) · topic:cloudevents
- [vanus-labs/vanus-connect](https://github.com/vanus-labs/vanus-connect) · topic:cloudevents
- [vardius/go-api-boilerplate](https://github.com/vardius/go-api-boilerplate) · topic:event-sourcing
- [vmware-tanzu/sources-for-knative](https://github.com/vmware-tanzu/sources-for-knative) · topic:cloudevents
- [wang2122/sprix-sage-router](https://github.com/wang2122/sprix-sage-router) · topic:multi-agent-systems
- [WenyuChiou/awesome-agentic-ai-zh](https://github.com/WenyuChiou/awesome-agentic-ai-zh) · topic:multi-agent-systems
- [Xe/olin](https://github.com/Xe/olin) · topic:event-sourcing
- [Yeachan-Heo/oh-my-claudecode](https://github.com/Yeachan-Heo/oh-my-claudecode) · topic:multi-agent-systems
- [yevhen/Streamstone](https://github.com/yevhen/Streamstone) · topic:event-sourcing
- [yoheinakajima/activegraph](https://github.com/yoheinakajima/activegraph) · topic:event-sourcing
- [zhaohaojie1998/Grey-Wolf-Optimizer-for-Path-Planning](https://github.com/zhaohaojie1998/Grey-Wolf-Optimizer-for-Path-Planning) · topic:multi-agent-systems
