# CC + FX: public repository screening, 2026-12-23

## Scope and reproducibility

This is architecture research, not a feature, security or licensing audit. No code ran, no account was connected and none of these projects was installed for the screening. Six read-only GitHub repository searches retrieved the first 50 results each (the connector's default ordering):

| Exact query | Returned |
|---|---:|
| [`topic:agent-client-protocol`](https://github.com/search?q=topic%3Aagent-client-protocol&type=repositories) | 50 |
| [`topic:agent-orchestration`](https://github.com/search?q=topic%3Aagent-orchestration&type=repositories) | 50 |
| [`topic:mcp-client`](https://github.com/search?q=topic%3Amcp-client&type=repositories) | 50 |
| [`topic:multi-agent`](https://github.com/search?q=topic%3Amulti-agent&type=repositories) | 50 |
| [`topic:llm-gateway`](https://github.com/search?q=topic%3Allm-gateway&type=repositories) | 50 |
| [`topic:llm-observability`](https://github.com/search?q=topic%3Allm-observability&type=repositories) | 50 |

300 result rows, **276** unique owner/repository names after exact-name deduplication. Live search rankings can change. 113 distinct default-branch README.md introductions (lines 1–64; at most 64 per file) were opened; **112 named README screens** and 146 further metadata-only candidates appear below. The remaining 18 raw candidates are counted but not linked; out-of-scope entries include account/session repackaging, unsupported quota workarounds and unrelated domains. One opened entry was withheld from the public inventory, and one additional official SDK introduction was read. The screen does not imply endorsement or provider permission.

## Method

Sort unique names lexically; skip obviously out-of-scope names; inspect default-branch README introductions in batches of eight until at least 110 successful introductory reads, then add a targeted official SDK as a replacement in the publishable sample. English keyword labels in the table are automated, may overlap, and can miss non-English descriptions. Empty labels do not imply absence. No stars, prices, access claims or model entitlements were used as selection proof.

| Match label | Text searched (case-insensitive) | Matches among 113 intros |
|---|---|---:|
| orchestration | orchestrat, coordina, workflow | 67 |
| protocol | agent client protocol, \bACP\b | 12 |
| tooling | model context protocol, \bMCP\b | 40 |
| observability | observability, tracing, trace, telemetry | 25 |
| gateway | llm gateway, model gateway, unified api, AI gateway | 13 |
| firstParty | official sdk, official cli | 0 |

## Shortlist based on primary documentation, independently of README keywords

- **Exact model controls**: [ACP Session Config Options](https://agentclientprotocol.com/protocol/v1/session-config-options) supplies real session choices, including optional model and reasoning selectors; clients apply a provider-reported option and re-read the resulting option list. Do not copy a provider's levels to others.
- **ChatGPT account access**: [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) plus [account-specific models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference). Requires app consent for eligible plan usage; a website login or a cached Codex catalog is not proof of permission.
- **Gemini / AI Studio**: [Gemini API OAuth](https://ai.google.dev/gemini-api/docs/oauth) is a Google Cloud project route, not the consumer chat subscription. The [2026 consumer Gemini CLI retirement](https://developers.google.com/gemini-code-assist/docs/deprecations/code-assist-individuals) overrides stale sign-in tutorials. Do not substitute a different product or billing model silently.
- **Claude**: [first-party Remote Control](https://code.claude.com/docs/en/remote-control) continues an actual local session; [integration conditions](https://code.claude.com/docs/en/legal-and-compliance) distinguish Anthropic native sign-in from external API credentials.
- **Copilot**: [GitHub Copilot SDK auth](https://docs.github.com/en/copilot/how-tos/copilot-sdk/auth/authenticate) and [SDK model/capability discovery](https://docs.github.com/en/copilot/how-tos/copilot-sdk/troubleshooting/compatibility) apply to GitHub Copilot, not the existing [consumer Microsoft Copilot](https://www.microsoft.com/en/copilot/termsofuse) account.
- **Peer coordination**: [A2A](https://a2a-protocol.org/latest/specification/) defines agent cards and task lifecycle; [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) connects tools. Neither protocol grants access to other accounts. A gateway/API façade likewise does not create authorization.

## Named candidates with README introduction inspected (112)

| Repository | Introductory keyword matches |
|---|---|
| [777genius/agent-teams-ai](https://github.com/777genius/agent-teams-ai) | orchestration |
| [AI-QL/tuui](https://github.com/AI-QL/tuui) | orchestration, tooling |
| [AIAgentAndy/DeepAA](https://github.com/AIAgentAndy/DeepAA) | tooling |
| [APIParkLab/APIPark](https://github.com/APIParkLab/APIPark) | gateway |
| [Abilityai/trinity](https://github.com/Abilityai/trinity) | observability |
| [Agenta-AI/agenta](https://github.com/Agenta-AI/agenta) | none |
| [ApodexAI/FrontierAgent](https://github.com/ApodexAI/FrontierAgent) | orchestration |
| [ArtificialAnalysis/Tokedex](https://github.com/ArtificialAnalysis/Tokedex) | orchestration, observability |
| [Astrmira/Varin](https://github.com/Astrmira/Varin) | orchestration |
| [Audrey-cn/agent-dispatch](https://github.com/Audrey-cn/agent-dispatch) | none |
| [BerriAI/litellm](https://github.com/BerriAI/litellm) | gateway |
| [BrokkAi/mjolnir](https://github.com/BrokkAi/mjolnir) | none |
| [BytePioneer-AI/codex-host](https://github.com/BytePioneer-AI/codex-host) | none |
| [CherryHQ/cherry-studio](https://github.com/CherryHQ/cherry-studio) | orchestration |
| [Continuum-AI-Corp/OrcaReplay](https://github.com/Continuum-AI-Corp/OrcaReplay) | observability |
| [CrommaAI/crommacode](https://github.com/CrommaAI/crommacode) | none |
| [EKKOLearnAI/ekko-studio](https://github.com/EKKOLearnAI/ekko-studio) | orchestration, tooling, observability |
| [ENTERPILOT/GoModel](https://github.com/ENTERPILOT/GoModel) | orchestration, observability, gateway |
| [Enderfga/claw-orchestrator](https://github.com/Enderfga/claw-orchestrator) | orchestration, protocol, tooling |
| [Eric-Song-Nop/mobvibe](https://github.com/Eric-Song-Nop/mobvibe) | orchestration, protocol |
| [EvanZhang008/open-walnut](https://github.com/EvanZhang008/open-walnut) | observability |
| [EverMind-AI/Raven](https://github.com/EverMind-AI/Raven) | orchestration, observability |
| [FailproofAI/failproofai](https://github.com/FailproofAI/failproofai) | orchestration, observability |
| [Fast-Editor/Lynkr](https://github.com/Fast-Editor/Lynkr) | gateway |
| [Fei-Craft/DS-Bot](https://github.com/Fei-Craft/DS-Bot) | none |
| [ForeactLabs/OpenExecutive](https://github.com/ForeactLabs/OpenExecutive) | orchestration, tooling |
| [FoundationAgents/MetaGPT](https://github.com/FoundationAgents/MetaGPT) | orchestration |
| [GetBindu/Bindu](https://github.com/GetBindu/Bindu) | orchestration |
| [GetBusbar/busbar](https://github.com/GetBusbar/busbar) | orchestration, tooling |
| [HKUDS/nanobot](https://github.com/HKUDS/nanobot) | orchestration |
| [HarnessMD/munder-difflin](https://github.com/HarnessMD/munder-difflin) | orchestration |
| [Helicone/helicone](https://github.com/Helicone/helicone) | observability, gateway |
| [Intelligent-Internet/zenith](https://github.com/Intelligent-Internet/zenith) | orchestration, protocol, tooling |
| [JudgmentLabs/judgeval](https://github.com/JudgmentLabs/judgeval) | observability |
| [Justin0504/Aegis](https://github.com/Justin0504/Aegis) | orchestration, observability |
| [Jwuthri/Tracely-ai](https://github.com/Jwuthri/Tracely-ai) | orchestration, observability |
| [KettuAI/Kettu](https://github.com/KettuAI/Kettu) | none |
| [Klavis-AI/klavis](https://github.com/Klavis-AI/klavis) | tooling |
| [Kochava-Studios/witsy](https://github.com/Kochava-Studios/witsy) | orchestration, tooling |
| [Kong/kong](https://github.com/Kong/kong) | orchestration, tooling, gateway |
| [KunAgent/Kun](https://github.com/KunAgent/Kun) | orchestration, gateway |
| [LAGcomcom/zen-gate](https://github.com/LAGcomcom/zen-gate) | none |
| [LibreChat-AI/LibreChat](https://github.com/LibreChat-AI/LibreChat) | tooling |
| [LucieEveille/kiwi-mem](https://github.com/LucieEveille/kiwi-mem) | none |
| [MervinPraison/PraisonAI](https://github.com/MervinPraison/PraisonAI) | orchestration, tooling |
| [Mintplex-Labs/anything-llm](https://github.com/Mintplex-Labs/anything-llm) | orchestration |
| [ModelEngine-Group/nexent](https://github.com/ModelEngine-Group/nexent) | orchestration |
| [Muvon/octomind](https://github.com/Muvon/octomind) | orchestration, protocol, tooling |
| [Muvon/octoweb](https://github.com/Muvon/octoweb) | orchestration, tooling |
| [NPC-Worldwide/npcpy](https://github.com/NPC-Worldwide/npcpy) | none |
| [NadirRouter/NadirClaw](https://github.com/NadirRouter/NadirClaw) | orchestration |
| [Nasiko-Labs/nasiko](https://github.com/Nasiko-Labs/nasiko) | none |
| [Necmttn/ax](https://github.com/Necmttn/ax) | orchestration |
| [Netis/heron](https://github.com/Netis/heron) | orchestration, observability |
| [Nexting-ai/nexting](https://github.com/Nexting-ai/nexting) | none |
| [NirDiamant/GenAI_Agents](https://github.com/NirDiamant/GenAI_Agents) | none |
| [NitroRCr/AIaW](https://github.com/NitroRCr/AIaW) | tooling |
| [OpenAgentPlatform/Dive](https://github.com/OpenAgentPlatform/Dive) | orchestration, tooling |
| [OpenByteInc/QuantDinger](https://github.com/OpenByteInc/QuantDinger) | tooling |
| [OpenSource03/harnss](https://github.com/OpenSource03/harnss) | orchestration, protocol, tooling |
| [OrchestratorInc/agent-orchestrator](https://github.com/OrchestratorInc/agent-orchestrator) | orchestration |
| [Orkas-AI/Orkas](https://github.com/Orkas-AI/Orkas) | observability |
| [PaperDebugger/paperdebugger](https://github.com/PaperDebugger/paperdebugger) | orchestration, tooling |
| [ParadevAI/Paradev](https://github.com/ParadevAI/Paradev) | orchestration, tooling |
| [Paritok-official/paritok-4b-v1](https://github.com/Paritok-official/paritok-4b-v1) | none |
| [Piebald-AI/gemini-cli-desktop](https://github.com/Piebald-AI/gemini-cli-desktop) | orchestration |
| [Pinvou/pinvou-agent](https://github.com/Pinvou/pinvou-agent) | orchestration, protocol, tooling |
| [Porabuild/Poracode](https://github.com/Porabuild/Poracode) | orchestration, protocol, tooling |
| [Portkey-AI/gateway](https://github.com/Portkey-AI/gateway) | orchestration, tooling, observability, gateway |
| [QuantumNous/new-api](https://github.com/QuantumNous/new-api) | gateway |
| [QuesmaOrg/awesome-ai-tokenomics](https://github.com/QuesmaOrg/awesome-ai-tokenomics) | observability |
| [RAIT-09/obsidian-agent-client](https://github.com/RAIT-09/obsidian-agent-client) | protocol, tooling |
| [RTGS2017/NagaAgent](https://github.com/RTGS2017/NagaAgent) | tooling |
| [Rheosoph/flow-like](https://github.com/Rheosoph/flow-like) | orchestration |
| [Sidiora-Labs/paxeer-monorepo](https://github.com/Sidiora-Labs/paxeer-monorepo) | none |
| [SoFluffyOS/lumide](https://github.com/SoFluffyOS/lumide) | protocol |
| [Stravia-AI/StraviaPlatform](https://github.com/Stravia-AI/StraviaPlatform) | orchestration, observability |
| [TeamWiseFlow/xiaobei](https://github.com/TeamWiseFlow/xiaobei) | none |
| [Tencent/LoopForge](https://github.com/Tencent/LoopForge) | orchestration |
| [ThinkInAIXYZ/deepchat](https://github.com/ThinkInAIXYZ/deepchat) | orchestration, protocol, tooling, observability |
| [ThinkWatchProject/ThinkWatch](https://github.com/ThinkWatchProject/ThinkWatch) | tooling, gateway |
| [ThinkWatchProject/ThinkWatch-Lite](https://github.com/ThinkWatchProject/ThinkWatch-Lite) | none |
| [TykTechnologies/tyk](https://github.com/TykTechnologies/tyk) | orchestration, tooling, gateway |
| [VoidenHQ/voiden](https://github.com/VoidenHQ/voiden) | none |
| [VoltAgent/voltagent](https://github.com/VoltAgent/voltagent) | orchestration, tooling, observability |
| [Waishnav/devspace](https://github.com/Waishnav/devspace) | orchestration, tooling |
| [YaoApp/yao](https://github.com/YaoApp/yao) | orchestration |
| [Yinglianchun/Serein](https://github.com/Yinglianchun/Serein) | tooling |
| [a5c-ai/babysitter](https://github.com/a5c-ai/babysitter) | orchestration |
| [agentclientprotocol/python-sdk](https://github.com/agentclientprotocol/python-sdk) | orchestration, protocol |
| [agentconnect-md/agentconnect](https://github.com/agentconnect-md/agentconnect) | orchestration, protocol |
| [agentscope-ai/agentscope](https://github.com/agentscope-ai/agentscope) | none |
| [ai-boost/awesome-harness-engineering](https://github.com/ai-boost/awesome-harness-engineering) | orchestration, tooling, observability |
| [alibaba/loongsuite-pilot](https://github.com/alibaba/loongsuite-pilot) | orchestration, observability |
| [alibaba/spring-ai-alibaba](https://github.com/alibaba/spring-ai-alibaba) | orchestration, tooling |
| [allswebtech/hoprig](https://github.com/allswebtech/hoprig) | orchestration |
| [amplifthq/openmeld](https://github.com/amplifthq/openmeld) | orchestration |
| [andyrewlee/awesome-agent-orchestrators](https://github.com/andyrewlee/awesome-agent-orchestrators) | orchestration, tooling |
| [apache/casbin-gateway](https://github.com/apache/casbin-gateway) | orchestration |
| [api7/aisix](https://github.com/api7/aisix) | observability, gateway |
| [apify/mcpc](https://github.com/apify/mcpc) | orchestration, tooling |
| [archestra-ai/archestra](https://github.com/archestra-ai/archestra) | orchestration, tooling, observability, gateway |
| [ascending-llc/jarvis-registry](https://github.com/ascending-llc/jarvis-registry) | orchestration, tooling, observability |
| [awslabs/cli-agent-orchestrator](https://github.com/awslabs/cli-agent-orchestrator) | orchestration |
| [awslabs/mcp](https://github.com/awslabs/mcp) | orchestration, tooling |
| [bestruirui/octopus](https://github.com/bestruirui/octopus) | none |
| [bojieli/ai-agent-book](https://github.com/bojieli/ai-agent-book) | none |
| [builderz-labs/mission-control](https://github.com/builderz-labs/mission-control) | orchestration |
| [bytedance/deer-flow](https://github.com/bytedance/deer-flow) | orchestration |
| [cesarandreslopez/sidekick-agent-hub](https://github.com/cesarandreslopez/sidekick-agent-hub) | orchestration |
| [cft0808/edict](https://github.com/cft0808/edict) | none |
| [modelcontextprotocol/python-sdk](https://github.com/modelcontextprotocol/python-sdk) | tooling, observability |

## Additional named metadata-only candidates (146)

- [cheshire-cat-ai/core](https://github.com/cheshire-cat-ai/core)
- [coaidev/coai](https://github.com/coaidev/coai)
- [coddy-project/coddy-agent](https://github.com/coddy-project/coddy-agent)
- [coder/acp-go-sdk](https://github.com/coder/acp-go-sdk)
- [codewhale-hq/Codewhale](https://github.com/codewhale-hq/Codewhale)
- [cola-io/codex-acp](https://github.com/cola-io/codex-acp)
- [comet-ml/opik](https://github.com/comet-ml/opik)
- [comet-ml/opik-mcp](https://github.com/comet-ml/opik-mcp)
- [comet-ml/opik-openclaw](https://github.com/comet-ml/opik-openclaw)
- [compozy/compozy](https://github.com/compozy/compozy)
- [conductor-oss/conductor](https://github.com/conductor-oss/conductor)
- [coze-dev/coze-loop](https://github.com/coze-dev/coze-loop)
- [cyberark/agentwatch](https://github.com/cyberark/agentwatch)
- [daodao97/chatmcp](https://github.com/daodao97/chatmcp)
- [databufflabs/databuff](https://github.com/databufflabs/databuff)
- [deepfates/cantrip](https://github.com/deepfates/cantrip)
- [deepset-ai/haystack](https://github.com/deepset-ai/haystack)
- [devchilll/scope](https://github.com/devchilll/scope)
- [different-ai/openwork](https://github.com/different-ai/openwork)
- [douglasmonsky/codex-usage-tracker](https://github.com/douglasmonsky/codex-usage-tracker)
- [eliasbiondo/antirion](https://github.com/eliasbiondo/antirion)
- [eneskirca/nodeterm](https://github.com/eneskirca/nodeterm)
- [evalstate/fast-agent](https://github.com/evalstate/fast-agent)
- [evilmartians/agent-prism](https://github.com/evilmartians/agent-prism)
- [ferro-labs/ai-gateway](https://github.com/ferro-labs/ai-gateway)
- [formulahendry/acp-ui](https://github.com/formulahendry/acp-ui)
- [formulahendry/vscode-acp](https://github.com/formulahendry/vscode-acp)
- [formulahendry/wechat-acp](https://github.com/formulahendry/wechat-acp)
- [future-agi/future-agi](https://github.com/future-agi/future-agi)
- [genai-io/san](https://github.com/genai-io/san)
- [go-nunu/nunu](https://github.com/go-nunu/nunu)
- [gogs/gogs](https://github.com/gogs/gogs)
- [google-gemini/gemini-cli](https://github.com/google-gemini/gemini-cli)
- [google/adk-python](https://github.com/google/adk-python)
- [google/elephant-goldfish-model](https://github.com/google/elephant-goldfish-model)
- [hamedgitty/bloks](https://github.com/hamedgitty/bloks)
- [happier-dev/happier](https://github.com/happier-dev/happier)
- [herdrdev/herdr](https://github.com/herdrdev/herdr)
- [huangjunsen0406/py-xiaozhi](https://github.com/huangjunsen0406/py-xiaozhi)
- [iffiX/neutrino](https://github.com/iffiX/neutrino)
- [iflytek/astron-agent](https://github.com/iflytek/astron-agent)
- [inferock/inferock-bench](https://github.com/inferock/inferock-bench)
- [infinitary-labs/infinitary-apps](https://github.com/infinitary-labs/infinitary-apps)
- [invana/invana](https://github.com/invana/invana)
- [jnMetaCode/agency-agents-zh](https://github.com/jnMetaCode/agency-agents-zh)
- [jnMetaCode/agency-orchestrator](https://github.com/jnMetaCode/agency-orchestrator)
- [joey-zhou/xiaozhi-esp32-server-java](https://github.com/joey-zhou/xiaozhi-esp32-server-java)
- [joeynyc/Grok-UI](https://github.com/joeynyc/Grok-UI)
- [juyterman1000/entroly](https://github.com/juyterman1000/entroly)
- [jwuthri-cloud/Tracely-ai](https://github.com/jwuthri-cloud/Tracely-ai)
- [katanemo/plano](https://github.com/katanemo/plano)
- [keinsaasforever/better-chatbot](https://github.com/keinsaasforever/better-chatbot)
- [kortix-ai/CompanyOS](https://github.com/kortix-ai/CompanyOS)
- [kungfu-systems/kungfu](https://github.com/kungfu-systems/kungfu)
- [kwaroran/Risuai](https://github.com/kwaroran/Risuai)
- [langfuse/langfuse](https://github.com/langfuse/langfuse)
- [langfuse/oss-llmops-stack](https://github.com/langfuse/oss-llmops-stack)
- [latitude-dev/latitude-llm](https://github.com/latitude-dev/latitude-llm)
- [leepokai/Codync](https://github.com/leepokai/Codync)
- [lili-luo/dsh-plugin-bundle](https://github.com/lili-luo/dsh-plugin-bundle)
- [lmdk321321/GPT-Rankings](https://github.com/lmdk321321/GPT-Rankings)
- [lmnr-ai/lmnr](https://github.com/lmnr-ai/lmnr)
- [localixai/localix-code](https://github.com/localixai/localix-code)
- [loopx-project/loopx](https://github.com/loopx-project/loopx)
- [lploc94/raw-cli](https://github.com/lploc94/raw-cli)
- [maximhq/bifrost](https://github.com/maximhq/bifrost)
- [mcp-router/mcp-router](https://github.com/mcp-router/mcp-router)
- [mcp-use/mcp-use](https://github.com/mcp-use/mcp-use)
- [mdiri-ai/SoduWork](https://github.com/mdiri-ai/SoduWork)
- [memodb-io/Acontext](https://github.com/memodb-io/Acontext)
- [microsoft/intelligent-terminal](https://github.com/microsoft/intelligent-terminal)
- [microsoft/mcp-for-beginners](https://github.com/microsoft/mcp-for-beginners)
- [mikecann/threadbear](https://github.com/mikecann/threadbear)
- [mlflow/mlflow](https://github.com/mlflow/mlflow)
- [mnfst/llm-gateway](https://github.com/mnfst/llm-gateway)
- [modelcontextprotocol/csharp-sdk](https://github.com/modelcontextprotocol/csharp-sdk)
- [modelcontextprotocol/java-sdk](https://github.com/modelcontextprotocol/java-sdk)
- [modelcontextprotocol/php-sdk](https://github.com/modelcontextprotocol/php-sdk)
- [modelcontextprotocol/ruby-sdk](https://github.com/modelcontextprotocol/ruby-sdk)
- [modelcontextprotocol/rust-sdk](https://github.com/modelcontextprotocol/rust-sdk)
- [modelcontextprotocol/typescript-sdk](https://github.com/modelcontextprotocol/typescript-sdk)
- [modelgo/dsh-modelgo-provider](https://github.com/modelgo/dsh-modelgo-provider)
- [mozilla-ai/otari](https://github.com/mozilla-ai/otari)
- [mvschwarz/openrig](https://github.com/mvschwarz/openrig)
- [n8n-io/n8n](https://github.com/n8n-io/n8n)
- [nanbingxyz/5ire](https://github.com/nanbingxyz/5ire)
- [natchster/glm-acp-agent](https://github.com/natchster/glm-acp-agent)
- [netease-youdao/LobsterAI](https://github.com/netease-youdao/LobsterAI)
- [nextlevelbuilder/goclaw](https://github.com/nextlevelbuilder/goclaw)
- [nitrocloudofficial/nitrostack](https://github.com/nitrocloudofficial/nitrostack)
- [nocobase/nocobase](https://github.com/nocobase/nocobase)
- [olimorris/codecompanion.nvim](https://github.com/olimorris/codecompanion.nvim)
- [omnigent-ai/omnigent](https://github.com/omnigent-ai/omnigent)
- [open-multi-agent/open-multi-agent](https://github.com/open-multi-agent/open-multi-agent)
- [openguardrails/openguardrails](https://github.com/openguardrails/openguardrails)
- [openlit/openlit](https://github.com/openlit/openlit)
- [openma-ai/open-managed-agents](https://github.com/openma-ai/open-managed-agents)
- [opensumi/core](https://github.com/opensumi/core)
- [outsourc-e/hermes-workspace](https://github.com/outsourc-e/hermes-workspace)
- [palico-ai/palico-ai](https://github.com/palico-ai/palico-ai)
- [paperclipai/paperclip](https://github.com/paperclipai/paperclip)
- [pibotspace/PiBot](https://github.com/pibotspace/PiBot)
- [pingdotgg/t3code](https://github.com/pingdotgg/t3code)
- [poolsideai/pool](https://github.com/poolsideai/pool)
- [puemos/lareview](https://github.com/puemos/lareview)
- [pydantic/logfire](https://github.com/pydantic/logfire)
- [ravitemer/mcphub.nvim](https://github.com/ravitemer/mcphub.nvim)
- [respanai/respan-gateway](https://github.com/respanai/respan-gateway)
- [ringhyacinth/Star-Office-UI](https://github.com/ringhyacinth/Star-Office-UI)
- [rlaope/oh-my-hermes](https://github.com/rlaope/oh-my-hermes)
- [rocketride-org/rocketride-server](https://github.com/rocketride-org/rocketride-server)
- [rohitg00/pro-workflow](https://github.com/rohitg00/pro-workflow)
- [rulego/rulego](https://github.com/rulego/rulego)
- [ruvnet/ruflo](https://github.com/ruvnet/ruflo)
- [sandbox-quantum/switch](https://github.com/sandbox-quantum/switch)
- [scasella/claude-flightdeck](https://github.com/scasella/claude-flightdeck)
- [seanbabalala/SiftGate](https://github.com/seanbabalala/SiftGate)
- [seira-bot/seira](https://github.com/seira-bot/seira)
- [sina2266/Gozar](https://github.com/sina2266/Gozar)
- [slopus/happy](https://github.com/slopus/happy)
- [spinabot/brigade](https://github.com/spinabot/brigade)
- [splunk/token-meter](https://github.com/splunk/token-meter)
- [stagewise-io/stagewise](https://github.com/stagewise-io/stagewise)
- [superplanehq/superplane](https://github.com/superplanehq/superplane)
- [taichuy/1flowbase](https://github.com/taichuy/1flowbase)
- [tashfeenahmed/circlechat](https://github.com/tashfeenahmed/circlechat)
- [the-open-agent/openagent](https://github.com/the-open-agent/openagent)
- [the-open-engine/zeroshot](https://github.com/the-open-engine/zeroshot)
- [theopenco/llmgateway](https://github.com/theopenco/llmgateway)
- [tinyhumansai/openhuman](https://github.com/tinyhumansai/openhuman)
- [tma1-ai/tma1](https://github.com/tma1-ai/tma1)
- [totec448-spec/chat-on-steroids](https://github.com/totec448-spec/chat-on-steroids)
- [traceroot-ai/traceroot](https://github.com/traceroot-ai/traceroot)
- [tryatlas/atlas](https://github.com/tryatlas/atlas)
- [tutti-os/tutti](https://github.com/tutti-os/tutti)
- [unstablebuild/rune](https://github.com/unstablebuild/rune)
- [vivekchand/clawmetry](https://github.com/vivekchand/clawmetry)
- [vllora/vllora](https://github.com/vllora/vllora)
- [vybenetwork/solana-mcp-vybe](https://github.com/vybenetwork/solana-mcp-vybe)
- [wiva-hq/CodeRail](https://github.com/wiva-hq/CodeRail)
- [wshobson/agents](https://github.com/wshobson/agents)
- [xerrors/Yuxi](https://github.com/xerrors/Yuxi)
- [yetone/magpie](https://github.com/yetone/magpie)
- [zds-xiaoxin/stardust](https://github.com/zds-xiaoxin/stardust)
- [zds-xiaoxin/stardust-legacy](https://github.com/zds-xiaoxin/stardust-legacy)
- [zhayujie/CowAgent](https://github.com/zhayujie/CowAgent)
