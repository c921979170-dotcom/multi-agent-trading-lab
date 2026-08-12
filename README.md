# Multi-Agent Trading Lab

本地优先的多智能体交易研究与模拟盘决策系统。项目把市场理解、交易判断、执行风控、最终裁决和复盘改进拆成五个职责明确的 Agent，并通过结构化对象完成协作。

> 项目定位是 Agent 编排、风险决策与工程验证，不提供投资建议，不宣称已验证盈利，也不批准无人值守实盘交易。

## 项目亮点

- 五角色协作：`market_intelligence`、`trade_thesis`、`execution_risk`、`commander`、`review_evolution`
- 本地模型优先：支持 Ollama、OpenAI-compatible 和 vLLM-compatible Provider
- 结构化决策：市场快照、交易命题、执行计划、风险状态和复盘结果均使用明确的数据结构
- 降级运行：模型不可用时，关键流程可以返回可解释的规则化结果
- 反馈闭环：复盘 Agent 生成 `active_constraints`，在下一轮约束判断、裁决和执行
- 人在回路：公开版本默认观察模式，只有显式启用 paper-action 开关并配置 OKX 模拟盘凭据后，才允许进入模拟盘订单调用路径
- 可查询性：支持通过 Telegram 命令查询状态、任务、Agent、最近会话和不交易原因

## 系统架构

```mermaid
flowchart LR
    A["Market snapshot"] --> B["Market intelligence"]
    B --> C["Trade thesis"]
    C --> D["Execution and risk"]
    D --> E["Commander decision"]
    E --> F{"Explicit paper-action gate"}
    F -->|disabled| G["Observe only"]
    F -->|enabled| H["OKX demo client"]
    E --> I["Review and evolution"]
    H --> I
    I --> J["Active constraints"]
    J --> C
    J --> D
    J --> E
```

| Agent | 职责 | 主要输出 |
|---|---|---|
| Market Intelligence | 汇总行情、识别市场状态、形成观察清单 | `market_state`、`watchlist`、`opportunity_map` |
| Trade Thesis | 形成可交易或不交易命题 | `bias`、`confidence`、`invalidation`、`no_trade_reason` |
| Execution Risk | 评估持仓、生成执行方案、应用风险约束 | `execution_plan`、`risk_state`、`constraints_applied` |
| Commander | 汇总上游输出并做最终裁决 | `TradeIntent` |
| Review Evolution | 复盘本轮决策并提炼下一轮约束 | `ReviewRecord`、`active_constraints` |

## 关键工程设计

### 1. Provider 与业务 Agent 解耦

Agent 只依赖统一的模型网关。Provider 选择、模型地址、超时和 API Key 均由环境配置提供，业务层不直接绑定具体推理服务。

### 2. 模型判断与确定性风险规则分层

模型负责表达市场判断和理由；凭据检查、执行开关、持仓上限及订单调用边界由确定性代码控制。公开版本在 `ENABLE_PAPER_ACTION_TEST=false` 时会直接阻止任何订单提交路径。

### 3. 可解释的失败与降级

模型、OKX 模拟盘或 OpenClaw 不可用时，运行状态会记录明确原因。系统可以输出 `NO_TRADE` 或规则化结果，而不是伪造成功。

### 4. 复盘约束回灌

复盘结果不仅生成文本报告，还会提炼为下一轮可执行约束，分别进入交易判断、执行风控与最终裁决阶段。

## 目录结构

```text
core/       Agent、编排运行时、结构化模型、任务和状态管理
exchange/   OKX 公共行情、模拟盘账户与订单边界
telegram/   Telegram 查询与报告入口
tools/      项目范围内的技能适配器
config/     Agent、模型、工具和交易研究配置
tests/      编排、Provider、约束反馈、查询与执行安全测试
```

## 快速开始

要求 Python 3.13 或更高版本。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

默认配置不会提交订单。若只想查看编排和降级行为，保持以下配置不变：

```dotenv
TRADER_MODE=demo
ENABLE_PAPER_ACTION_TEST=false
OKX_DEMO_API_KEY=
OKX_DEMO_API_SECRET=
OKX_DEMO_PASSPHRASE=
```

如需连接本地 Ollama：

```dotenv
MODEL_PROVIDER=ollama_native
LOCAL_MODEL_NAME=your-local-model
LOCAL_MODEL_BASE_URL=http://127.0.0.1:11434
```

运行单轮研究会话：

```powershell
$env:PYTHONPATH=(Get-Location).Path
.\.venv\Scripts\python.exe run_ai_trader.py --once
```

运行测试：

```powershell
$env:PYTHONPATH=(Get-Location).Path
.\.venv\Scripts\python.exe -m pytest -q
```

本次公开快照在 Python 3.14.5 上验证结果为 `20 passed, 1 skipped`。跳过项是需要本地 OpenAI-compatible 模型服务的真实调用测试；离线状态探测仍通过。

## 安全边界

- 只支持 OKX 模拟盘客户端，不把真实交易描述为已验证能力
- 缺少模拟盘凭据时禁止订单调用
- `ENABLE_PAPER_ACTION_TEST` 未显式启用时禁止订单调用
- Telegram Token、交易所凭据、聊天 ID、数据库和运行日志均不进入仓库
- 模型输出不能绕过确定性执行门禁
- 当前结果不能证明策略具有正期望或可用于实盘资金

## 当前限制

- 测试以离线单元测试和本地组件验证为主
- 本地模型质量取决于使用者选择的模型与推理配置
- OpenClaw 技能发现属于可选集成，不是核心编排的必要依赖
- 订单生命周期、成交回报对账和实盘级保护单状态机不属于本公开版本的完成范围

## 第三方组件

项目通过公开接口选择性连接 Ollama、OpenClaw、Promptfoo、Telegram 和 OKX Demo。仓库不包含这些项目的上游源码；各组件仍受其自身许可和服务条款约束。
