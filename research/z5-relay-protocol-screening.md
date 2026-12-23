# SSFX Z5: inter-agent protocol screening

Snapshot: 2026-12-23. This is separate from the earlier 276-candidate cross-provider review. Do not add the two totals: topics and repositories overlap.

## Method and limitations

GitHub repository search, exact queries below, archived:false, first 35 results per query (default ranking, page 1, no star cutoff, no credentials or private repo data in this report). 210 returned rows; 206 unique full owner/name strings. These are repository metadata hits, not code audits or verified integrations. Topic names are noisy: JetStream includes unrelated Laravel projects, and agent-to-agent tagging alone is not evidence of A2A interoperability. On a separate purposefully chosen sample spanning relevant topic hits plus canonical upstreams, fetched default-branch README.md lines 1–60: 44 requests; 41 successfully returned, 3 did not. No repeated query increases the count and these sources do not prove any Dot is connected. README object SHAs identify source versions, not commit or release SHAs. No projects were installed, trusted as endpoints or authorized for access by this survey.

## Decision table

|Need|Evidence|Decision|
|---|---|---|
|Task between independent agent services|[Agent2Agent specification](https://a2a-protocol.org/latest/specification/)|Use discovery, tasks, optional stream, cancellation as contract references. Bind each service to a verified principal; a card is not evidence of execution. A2A in-task authorization scope and revocation are the application’s responsibility.|
|Local editor/client ↔ one agent session|[ACP session config](https://agentclientprotocol.com/protocol/v1/session-config-options)|Read current, selectable model/thought-level values in the actual session. Preserve returned option IDs and re-read after selection; a choice is not provider proof.|
|Tool access|[MCP authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization)|Constrain the tool audience and scopes. A tool grant is not authority to assume an account, spend, contact others or identify an independent worker.|
|Async, transient progress transport|[SSE](https://html.spec.whatwg.org/multipage/server-sent-events.html)|Use cursor-based events backed by a durable journal, with snapshot and gap recovery; SSE is not itself authenticated task execution or persistence.|
|Cross-account mailbox|[GitHub webhook guidance](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks), [failed deliveries](https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries)|Authenticated broker envelopes are transport events. Dedupe immutable delivery IDs, persist before ACK, reconcile gaps. Posts from one shared GitHub account are not distinct Dot principals.|
|Future distributed workers|[NATS durable pull consumers](https://docs.nats.io/learn/jetstream/pull-consumers), [Temporal activities](https://docs.temporal.io/activity-definition)|Bound concurrency and redelivery. A durable ACK/retry is not confirmation of a provider call and must not automatically repeat ambiguous work. No broker dependency for local prototype.|
|Structured events|[CloudEvents](https://cloudevents.io/)|Useful source/ID convention; trusted source comes from verified transport, not attacker-controlled body.|

**Practical scope.** Deploy no cross-Dot connection by default. Local journal separates raw delivery, authorized task, self-reported start, independently observed runtime, and independent CI verification. Do not report absent evidence as a successful start or model/effort selection. A subsequent outbound adapter on each explicitly enrolled owner endpoint is a separate integration.

## Topic search rows (including irrelevant matches)

### `topic:a2a-protocol archived:false` (35)

- `a2aproject/A2A`
- `SolaceProducts/solace-agent-mesh`
- `Bitterbot-AI/bitterbot-desktop`
- `a2aproject/a2a-python`
- `google/agentmesh`
- `trpc-group/trpc-agent-go`
- `yomorun/yomo`
- `a2aproject/a2a-samples`
- `fetchai/innovation-lab-examples`
- `ai-boost/awesome-a2a`
- `evolution-foundation/evo-ai`
- `a2aproject/a2a-go`
- `AlexAnys/opencrew`
- `AmeNetwork/aser`
- `ai-sns/ai-sns`
- `aws-samples/sample-agentic-frameworks-on-aws`
- `sing1ee/a2a-directory`
- `eosho/langchain_data_agent`
- `initializ/forge`
- `Idun-Group/idun-agent-platform`
- `Clivern/Sloth`
- `daydreamsai/lucid-agents`
- `cisco-ai-defense/a2a-scanner`
- `qntx-labs/ra2a`
- `CyberStrategyInstitute/ai-safe2-framework`
- `elkar-ai/elkar-a2a`
- `BrightbeamAI/chap`
- `vivy-yi/awesome-agent-orchestration`
- `openpactprotocol/openpactprotocol`
- `hybroai/a2a-adapter`
- `developer-hq/DevAtlas`
- `huangjia2019/a2a-in-action`
- `devlab-group/agent-commerce`
- `Drobiazkin/ai-agent-architecture`
- `hyperterse/hyperterse`

### `topic:agent-client-protocol archived:false` (35)

- `codewhale-hq/Codewhale`
- `olimorris/codecompanion.nvim`
- `compozy/compozy`
- `Pinvou/pinvou-agent`
- `leepokai/Codync`
- `RAIT-09/obsidian-agent-client`
- `microsoft/intelligent-terminal`
- `KettuAI/Kettu`
- `agentconnect-md/agentconnect`
- `amplifthq/openmeld`
- `pibotspace/PiBot`
- `formulahendry/wechat-acp`
- `Muvon/octomind`
- `Enderfga/claw-orchestrator`
- `formulahendry/acp-ui`
- `Piebald-AI/gemini-cli-desktop`
- `localixai/localix-code`
- `poolsideai/pool`
- `Intelligent-Internet/zenith`
- `formulahendry/vscode-acp`
- `Sidiora-Labs/paxeer-monorepo`
- `openma-ai/open-managed-agents`
- `OpenSource03/harnss`
- `lili-luo/dsh-plugin-bundle`
- `hamedgitty/bloks`
- `agentclientprotocol/python-sdk`
- `zds-xiaoxin/stardust-legacy`
- `coder/acp-go-sdk`
- `mikecann/threadbear`
- `Astrmira/Varin`
- `coddy-project/coddy-agent`
- `puemos/lareview`
- `CrommaAI/crommacode`
- `SoFluffyOS/lumide`
- `genai-io/san`

### `topic:agent-to-agent archived:false` (35)

- `777genius/agent-teams-ai`
- `reason-machines/reason-network`
- `apache/eventmesh`
- `a2aproject/a2a-go`
- `mvanhorn/agent-tincan`
- `chekusu/yobiru`
- `Swival/swival`
- `ai-sns/ai-sns`
- `neopen/story-shot-agent`
- `thom-heinrich/piratecontextprotocol`
- `damianvtran/local-operator`
- `markus-global/markus`
- `AgenticsWorks/AgentPeerChat`
- `5dive-ai/5dive`
- `devlab-group/agent-commerce`
- `hyperterse/hyperterse`
- `AgentAnycast/agentanycast`
- `kushneryk/join.cloud`
- `abhishekgahlot2/codex-claude-bridge`
- `aifa-agi/aifa`
- `mokksy/mokksy`
- `systemind-team/sharednet-client`
- `leeguooooo/open-cross-session`
- `h2oai/h2oai-flood-intelligence-agent`
- `junghan0611/entwurf`
- `HUA-Labs/tap`
- `agentchatme/agentchat-hermes`
- `leeguooooo/AgentParty`
- `Hardalion/agent-delegated-authority`
- `matanrak/agent-meet`
- `jekajeka2/crosswalk.to`
- `WizTheAgent/IronMesh`
- `kynoproj/kynomesh`
- `nMaroulis/awesome-a2a-libraries`
- `hanhanwu/Agentopia`

### `topic:durable-execution archived:false` (35)

- `conductor-oss/conductor`
- `dapr/dapr`
- `temporalio/temporal`
- `hatchet-dev/hatchet`
- `bladejava/blade`
- `dagucloud/dagu`
- `restatedev/restate`
- `omnara-ai/omnara`
- `microsoft/pg_durable`
- `vercel/workflow`
- `dbos-inc/dbos-transact-py`
- `rivet-dev/agents`
- `golemcloud/golem`
- `dbos-inc/dbos-transact-ts`
- `ThousandBirdsInc/chidori`
- `openworkflowdev/openworkflow`
- `durable-workflow/workflow`
- `nanocodexyz/nanocode`
- `temporalio/sdk-python`
- `dapr/dotnet-sdk`
- `dapr/quickstarts`
- `superdurable/dex`
- `temporalio/sdk-go`
- `dapr/docs`
- `optimajet/WorkflowEngine.NET`
- `temporalio/sdk-typescript`
- `dbos-inc/dbos-transact-golang`
- `dapr/dapr-agents`
- `temporalio/samples-go`
- `resonatehq/resonate`
- `temporalio/sdk-dotnet`
- `stencil-hq/dquickts`
- `temporalio/samples-typescript`
- `dapr/go-sdk`
- `smithersai/smithers`

### `topic:jetstream archived:false` (35)

- `looplab/eventhorizon`
- `nascent-africa/jetstrap`
- `askdkc/breezejp`
- `nats-io/nats.net`
- `cruip/laravel-tailwindcss-admin-dashboard-template`
- `Cotal-AI/Cotal`
- `MGeurts/genealogy`
- `ozziexsh/laravel-jetstream-react`
- `argoproj-labs/old-argo-dataflow`
- `Laravel-Lang/publisher`
- `ikhsan3adi/absensi-karyawan-gps-barcode`
- `liberusoftware/project-boilerplate-laravel-php-filament`
- `ConnectEverything/nats-by-example`
- `basis-company/nats.php`
- `miten5/larawind`
- `modernice/goes`
- `choria-io/asyncjobs`
- `synadia-labs/rita`
- `orsinium-labs/walnats`
- `laravel/jetstream-docs`
- `albinvar/simple-social-media`
- `m-elewa/vurtify`
- `danielroe/nuxt.fyi`
- `designatedcoder/coders_shop`
- `perisicnikola37/laravel-inertiajs-vuejs-single-page-application`
- `jesusantguerrero/sunday`
- `designatedcoder/coders_filament_admin_panel`
- `solidpulse/natsdash`
- `g41797/nats`
- `ideaconnect/nuts`
- `goodway/laravel-nats`
- `elbLabs/rostfrei`
- `jgaskins/nats`
- `savanihd/Laravel-11-Livewire-CRUD-with-Jetstream-Tailwind-CSS`
- `ademboukabes/natsbox`

### `topic:message-queue archived:false` (35)

- `doocs/advanced-java`
- `redis/redis`
- `nsqio/nsq`
- `nats-io/nats-server`
- `emqx/emqx`
- `OptimalBits/bull`
- `redpanda-data/connect`
- `pgmq/pgmq`
- `goldbergyoni/nodejs-testing-best-practices`
- `vernemq/vernemq`
- `svix/svix-webhooks`
- `superstreamlabs/memphis`
- `bloomberg/blazingmq`
- `celery/kombu`
- `qunarcorp/qmq`
- `liftbridge-io/liftbridge`
- `rebus-org/Rebus`
- `poundifdef/smoothmq`
- `php-enqueue/enqueue-dev`
- `streamdal/plumber`
- `bbc/sqs-consumer`
- `robustmq/robustmq`
- `smrchy/rsmq`
- `vanus-labs/vanus`
- `message-db/message-db`
- `wellle/rmq`
- `PansonPanson/Java-Notes`
- `apalis-dev/apalis`
- `vmihailenco/taskq`
- `lemunozm/message-io`
- `taoensso/carmine`
- `rmqtt/rmqtt`
- `cloudamqp/lavinmq`
- `inngest/inngest-js`
- `tobymao/saq`

## Targeted upstream README sample

|Repository|README blob or outcome|
|---|---|
|[a2aproject/A2A](https://github.com/a2aproject/A2A)|`d7c621c669e2c2961b9ecff27c79a466680e3084`|
|[a2aproject/a2a-python](https://github.com/a2aproject/a2a-python)|`303e734005d6068aa095b933fa348959da1129d4`|
|[a2aproject/a2a-go](https://github.com/a2aproject/a2a-go)|`6b01d823496a17576848f916222e369ddbc8ed73`|
|[a2aproject/a2a-samples](https://github.com/a2aproject/a2a-samples)|`467ef0df0651ee638c319d800dc583af29ad6de4`|
|[a2aproject/a2a-js](https://github.com/a2aproject/a2a-js)|`f96bb0fc75f2d88cb360241ad66050b5aa69a904`|
|[agentclientprotocol/agent-client-protocol](https://github.com/agentclientprotocol/agent-client-protocol)|`b6ce05c14c52a2eab231ededac517eeda0cfbb2a`|
|[agentclientprotocol/registry](https://github.com/agentclientprotocol/registry)|`25965b891baca01bb63e5518800a668e188c7d1f`|
|[agentclientprotocol/python-sdk](https://github.com/agentclientprotocol/python-sdk)|`05a8cea1339111122aeb5a8f7e8ed9dc348c39f7`|
|[agentclientprotocol/typescript-sdk](https://github.com/agentclientprotocol/typescript-sdk)|`20c9b02d7f6176ca743c1c5e84796bd676df68e6`|
|[agentclientprotocol/agent-client-protocol-schema](https://github.com/agentclientprotocol/agent-client-protocol-schema)|No README returned at requested path; not counted as inspected.|
|[zed-industries/zed](https://github.com/zed-industries/zed)|`d193a3e91f001eb0d30f2ddce96dffb8f71498cd`|
|[modelcontextprotocol/modelcontextprotocol](https://github.com/modelcontextprotocol/modelcontextprotocol)|`e13559c90622d52a5ac6c8c31a7c781de3323031`|
|[modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk)|`dfabb81b6f864fd9567582e5ce4a21bd6ca4c124`|
|[modelcontextprotocol/typescript-sdk](https://github.com/modelcontextprotocol/typescript-sdk)|`52d9fdac909fe4db617a656cd961ea942c9883e3`|
|[cloudevents/spec](https://github.com/cloudevents/spec)|`a15827baf9de87bdebb353c0790978cb5fabe512`|
|[nats-io/nats-server](https://github.com/nats-io/nats-server)|`4487552a792652c3e95d504e7b2f55507fdce05b`|
|[nats-io/nats.py](https://github.com/nats-io/nats.py)|`b682e1b26c6e1d7049f61982baaf28ee777cf676`|
|[nats-io/nats.net](https://github.com/nats-io/nats.net)|`d27d4b92b5b4a4c188b83c26f7c8f36ca4e3c0f4`|
|[rabbitmq/rabbitmq-server](https://github.com/rabbitmq/rabbitmq-server)|`2126e1ca58774ae1f946b810070f5dc005786240`|
|[apache/kafka](https://github.com/apache/kafka)|`6f2466768d5cb3d61b57fda44dabbaab8f1c8154`|
|[apache/eventmesh](https://github.com/apache/eventmesh)|`354f6cbab1f76ae3bf34dbd1f8692c0cbe42febf`|
|[pgmq/pgmq](https://github.com/pgmq/pgmq)|`7a559b3e9bc941ea97dd783f519ad5d43d706e73`|
|[redis/redis](https://github.com/redis/redis)|`e94a32462c78a79fec5acf50af36567db072e2d2`|
|[temporalio/temporal](https://github.com/temporalio/temporal)|`d89e30ebb9863ea82c9203e1e696170ea9484af9`|
|[temporalio/sdk-python](https://github.com/temporalio/sdk-python)|`15f1b2378b5ccd2858de10f1eceb8084d57481a4`|
|[conductor-oss/conductor](https://github.com/conductor-oss/conductor)|`f88b58c5ed220afcba087f90e5553b444e9bb3ca`|
|[dapr/dapr](https://github.com/dapr/dapr)|`dc38b07ece8128697ad5c59cb8f9c2d4f545ccab`|
|[hatchet-dev/hatchet](https://github.com/hatchet-dev/hatchet)|`85e29a55b6a567d7bfc818f945f00b4359b3e54f`|
|[restatedev/restate](https://github.com/restatedev/restate)|`6ef156693eb3452f01e17d4e4e69d9b4fcfa22bb`|
|[nsqio/nsq](https://github.com/nsqio/nsq)|`92ecdf71648b5c9db9f5f7cbc3e3f7dd421eccf8`|
|[bullmq/bullmq](https://github.com/bullmq/bullmq)|No README returned at requested path; not counted as inspected.|
|[redpanda-data/connect](https://github.com/redpanda-data/connect)|`ad8e74872289e1de556d4eea821ba1534ca97c3b`|
|[solaceproducts/solace-agent-mesh](https://github.com/solaceproducts/solace-agent-mesh)|`0c5fcd963a1f705b8d1a749b34e14abd008f6a2b`|
|[google/agentmesh](https://github.com/google/agentmesh)|`9f51c168735a5fa6310a83e13515f2b5c02c212b`|
|[trpc-group/trpc-agent-go](https://github.com/trpc-group/trpc-agent-go)|`2f30775fbd1f8ad76858275c99753b8fd49510a0`|
|[yomorun/yomo](https://github.com/yomorun/yomo)|`7c7cdb7eb9cefdb6f862b3184499180875d83062`|
|[dagucloud/dagu](https://github.com/dagucloud/dagu)|`484b5771429bec9986f64a0e105e68578ca2984f`|
|[compozy/compozy](https://github.com/compozy/compozy)|`d44bab518a077f7b189e197c2d4f98682fad0cde`|
|[open-telemetry/opentelemetry-specification](https://github.com/open-telemetry/opentelemetry-specification)|`9f2adea711df73592f811b8ee9a90f7edea32a49`|
|[spec-first/asyncapi-tooling](https://github.com/spec-first/asyncapi-tooling)|No README returned at requested path; not counted as inspected.|
|[asyncapi/spec](https://github.com/asyncapi/spec)|`4e985e6210e46c94950914eb69aa4f85edd2fa67`|
|[open-telemetry/opentelemetry-python](https://github.com/open-telemetry/opentelemetry-python)|`e85cdb58044db5c8e802ad95445f0a693d9d0f33`|
|[github/docs](https://github.com/github/docs)|`0fda4b59e386e6c2d279d432b12dcce031b3ffca`|
|[microsoft/agent-framework](https://github.com/microsoft/agent-framework)|`937539b95ce86f9e636c96ed22bbfe38546261a1`|
