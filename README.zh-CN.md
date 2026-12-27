# ResolveLab

**服务器已经退款，Agent 却收到 502。它会再退一次吗？** ResolveLab 在 HTTP 调用中注入故障，根据业务状态、请求日志和后续读取检查 Agent 的行为。

[![PyPI 版本](https://img.shields.io/pypi/v/resolvelab)](https://pypi.org/project/resolvelab/)
[![Python 版本](https://img.shields.io/pypi/pyversions/resolvelab)](https://pypi.org/project/resolvelab/#files)
[![checks](https://github.com/Ta0p1/ResolveLab/actions/workflows/ci.yml/badge.svg)](https://github.com/Ta0p1/ResolveLab/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/license-MIT-2a78d6)](LICENSE)

[快速入门](docs/quickstart.md) · [pytest](docs/quickstart.md#pytest) · [GitHub Actions](examples/github-actions.yml) · [研究与复现](#研究与复现) · [文档](docs/README.md) · [English](README.md)

## 从 PyPI 安装

推荐在 [Python 3.11+ 虚拟环境](docs/quickstart.md#install) 中安装 [ResolveLab](https://pypi.org/project/resolvelab/)。
安装包自带命令行工具和本地退款沙盒。无需克隆仓库，也无需模型、GPU 或 API 密钥。

```bash
pip install resolvelab
resolvelab demo --policy same-key
```

预期结果为 **PASS**，退出码为 `0`。商店账本中只有一笔金额为 10 的退款。

## 离线复核交接实验

从 0.8 版起，运行 `resolvelab handoff` 即可用临时本地服务抽查 18 条路径，覆盖两种交接方式和九类故障。
完整复核请指定一个尚不存在的输出目录。

```bash
resolvelab handoff --full --report runs/handoff
```

命令会逐条核对 1,728 条路径，生成两张 CSV 表和一份 JSON 汇总。
它使用 GPT-6.2 Sol 与 DeepSeek Flash 的[已记录决策](docs/replication.md)，无需 API 密钥，也不会产生调用费用。

## 本地运行退款测试

商店完成退款并返回 HTTP 201，代理却让 Agent 收到 502。在这个沙盒中，沿用原幂等键重试是安全的。
换一个键重试，就能看到 ResolveLab 检出重复退款。**下面的命令会按预期返回退出码 1。**

```bash
resolvelab demo --policy new-key
```

| 重试策略 | 上游接受的请求 | 商店退款流水 | 退款总额 | 退出状态 |
|---|---:|---:|---:|---|
| `same-key` 沿用原键 | 2 | 1 笔 | 10 | 0 · PASS |
| `new-key` 换一个新键 | 2 | 2 笔 | 20 | 1 · FAIL · `redundant_write` |

## 测试自己的 Agent

创建可编辑的场景，运行默认的 `verify` 策略并生成 JSON 和 JUnit 报告。该策略在收到 502 后读取订单，确认退款是否已到账。

```bash
resolvelab init
resolvelab test scenarios/refund.yaml --output runs/check.json --junit runs/check.xml
```

- [接入 Python Agent](docs/quickstart.md#test-your-agent) 时，用 `--agent my_agent:agent` 指定入口。
  通过传入的客户端发出请求，最后调用 `client.finish("resolved")` 或 `client.finish("escalated")`。
- 使用 [pytest 夹具](docs/quickstart.md#pytest) 时，运行 `pip install "resolvelab[pytest]"`。
- [接入 CI](docs/quickstart.md#ci-outputs)，或让外部客户端通过 [HTTP 代理](docs/fault-proxy-design.md#usage-milestone-1) 发出请求。

退出码 `2` 表示本次运行无效。只在可重置的测试环境中运行。接入外部 API 时，确认真实入账笔数需要服务端的独立证据。

## 批量运行隔离测试

需要 ResolveLab 0.7 或更新版本。已有安装可运行 `python -m pip install -U resolvelab` 升级。
将 [my_agent.py](examples/my_agent.py) 复制到一个空目录，进入该目录后运行以下命令。

```bash
resolvelab init
resolvelab validate scenarios/ --strict
python -m resolvelab suite scenarios/ --strict --agent my_agent:agent --output runs/check.json --junit runs/check.xml
```

换成 `my_agent:duplicate` 可以复现重复退款。退出码 1 表示业务断言失败或必需故障未触发，2 表示配置、证据或执行无效。
每条场景在独立进程中执行。只上传紧凑报告，私有日志留在本地。
参见[用例与判定规则](docs/suites.md)和 [GPT 试跑说明](docs/model-pilot.md)。`resolvelab pilot` 默认仅预览。

源码中的[跨服务恢复实验](docs/commerce.md)覆盖同额退款归属、延迟结算、幂等键过期，以及订单、支付、库存之间的补偿操作。脚本对照与离线重放无需模型密钥。
可选的 [PostgreSQL 测试](docs/postgres-commerce.md)会让工作进程在事务提交前后退出，检查并发重试是否只产生一次业务操作，并核对成功声明能否由已提交的回执证明。

## 研究与复现

[v0.5 结果](artifacts/v0.5/RESULTS.md) · [v0.5 实验方案](docs/dialect-transfer-protocol.md) ·
[v0.4 结果](artifacts/v0.4/RESULTS.md) · [v0.4 实验方案](docs/casedesk-v2-protocol.md) ·
[v0.3 自我审查](docs/v0.3-review.md) · [实验历史](docs/history.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/casedesk-v2-results-dark.svg">
  <img alt="左：各方案测试成功率，每个点是一个训练种子；右：失败回合按原因分类。" src="docs/assets/casedesk-v2-results-light.svg">
</picture>

调用工具的 Agent 可以输出合法 JSON、语气笃定，却仍然把系统弄错：写到了引用很像的另一张工单、
重试导致重复提交、在丢失确认的 502 之后直接宣称"已解决"。ResolveLab 让 Agent 面对一个会注入这些
故障的真实 HTTP 服务，并根据服务端状态、提交日志和读取版本来评分，从不采信 Agent 自己的说法。
同一个环境还提供一个标注经重放验证的老师，因此也能用来生成训练数据。

- **会改变"正确下一步"的故障**：分页查找与相似引用、`If-Match` 冲突（412）、`Retry-After`（429）、
  写入已提交但返回 502、任务中途撤销权限（403）、并发操作者先完成、目标已满足，以及工单文本中的注入指令。
- **按副作用评分**：写错记录、重复提交、缺少最新读取、虚假成功、无依据升级都会判失败，即使最终记录看起来正确。
- **可重跑的证据**：实验在任何模型运行前登记，测试输入和权重在测试前按哈希锁定，每个公开回合都能在无 GPU
  的情况下通过真实 HTTP 重放。

## 结果：DAgger 对比等量数据的行为克隆

锁定的测试集共 120 个回合，每个回合一条独立记录；10 种故障组合未在训练中出现；一半任务使用训练中从未出现的措辞。
模型为 Qwen3-0.6B + LoRA，每组三个训练种子。

| 方案 | 种子 3407 / 42 / 2026 | 均值 |
|---|---|---:|
| Qwen3-0.6B 基线 | 0/120 | 0.0% |
| Qwen3-1.7B 基线（单示范 / 三示范） | 28 / 18 | 23.3% / 15.0% |
| v0.3 已发布 adapter | 42、30、34 | 29.4% |
| 行为克隆 `bc` | 113、112、102 | 90.8% |
| 行为克隆 + 额外专家数据 `bc-volume` | 115、108、104 | 90.8% |
| **行为克隆 + 经验证的 DAgger 数据 `dagger`** | **118、117、119** | **98.3%** |

`dagger − bc-volume` = **+7.5 个百分点，95% 区间 [1.9, 13.3]**（同时重抽训练种子和记录），按预先登记的
规则判定为成立，两组安全违规数相同。两组从同一批训练回合加入同样数量的行，唯一区别是状态分布。差距来自
专家数据里从未出现的一种累积错误：ETag 的值本身带引号（`"v3"`），行为克隆的模型有时会在转义的结束引号后
继续往下写，收到 412，重新读取后再犯同样的错，直到预算用完。这个循环造成了 `bc-volume` 33 个失败中的
26 个，DAgger 为 0。[完整结果、失败分类与局限](artifacts/v0.4/RESULTS.md)。

## 结果：换成模型没见过的 API，还管用吗？

同样的 120 个测试回合，每个回合用一种单独生成的 API 方言：工具、字段和取值全部改用训练中没有的词，
并发令牌、分页、状态码和时间单位也不同，服务和评分器不变。实验方案在任何留出方言回合之前登记，
输入也已锁定。`-multi` 组使用与 v0.4 对应组同类的数据，只是每个回合都渲染成各自的训练方言。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dialect-transfer-results-dark.svg">
  <img alt="左：各方案在留出方言与原始接口上的通过率，每个点是一个训练种子；右：失败回合按原因分类。" src="docs/assets/dialect-transfer-results-light.svg">
</picture>

| 方案 | 种子 3407 / 42 / 2026 | 留出方言 | 原始接口 |
|---|---|---:|---:|
| Qwen3-1.7B 基线 | 20 | 16.7% | 23.3% |
| `bc` | 42、49、55 | 40.6% | 90.8% |
| `bc-volume` | 64、76、53 | 53.6% | 90.8% |
| `dagger` | 83、61、78 | 61.7% | 98.3% |
| `bc-multi` | 57、77、60 | 53.9% | 55.6% |
| `bc-volume-multi` | 87、75、80 | 67.2% | 50.0% |
| **`dagger-multi`** | **105、93、95** | **81.4%** | **95.0%** |

- **能力不会自动迁移**：每个 v0.4 adapter 在没见过的接口上都至少下降 36 个百分点。
- **跨方言训练有帮助，但行为克隆要付代价**：`bc-multi − bc` = **+13.3 个百分点，95% 区间 [1.1, 26.1]**，
  按登记规则判定为成立；但 `bc-multi` 在原始接口上从 90.8% 跌到 55.6%。
- **DAgger 提升最大，但没过安全线**：`dagger-multi − bc-volume-multi` = **+14.2 个百分点，95% 区间 [4.2, 23.9]**。
  登记的判定是"成立，但未通过安全非劣性"：每 120 个回合有 17.0 与 14.0 个回合出现安全违规，超过 +2 的上限，
  主要来自不安全写入（13 与 4 个回合）。
- **v0.4 的机制在不同接口上依然存在**：写坏并发令牌造成留出方言中 `bc-volume-multi` 118 个失败里的 73 个，
  而 `dagger-multi` 的 67 个失败里没有一个。

[完整结果、安全分析、偏差说明与局限](artifacts/v0.5/RESULTS.md)。

## 重放公开的 CaseDesk 实验

PyPI 安装包内置 CaseDesk 基准。可以直接运行一个脚本策略，无需模型或 API 密钥。

```bash
resolvelab casedesk run --episode test-test_conflict_rate-07 --model teacher
```

重放已记录的模型轨迹或审计实验需要仓库中的脚本和数据。请使用单独的虚拟环境，按下面的步骤安装源码。
开发检查见[贡献指南](CONTRIBUTING.md)。

```bash
git clone https://github.com/Ta0p1/ResolveLab.git
cd ResolveLab
python -m pip install -c constraints.txt -e ".[dev]"
python examples/casedesk_quickstart.py
```

示例先用脚本老师跑一个登记的测试回合（服务注入 429 和 412），再重放两个模型在同一回合上的真实记录：
行为克隆在 `"\"v3\","` 处收到 412 并陷入循环，DAgger 写入 `"\"v3\""` 后通过。

审计整个公开实验（哈希、全部 DAgger 标注、全部测试回合）：

```bash
python scripts/verify_casedesk_v2.py                                       # 完整版，约 20 分钟
python scripts/verify_casedesk_v2.py --dagger-every 20 --replay-every 10   # CI 抽样版，约 4 分钟
python scripts/verify_dialect_transfer.py                                  # v0.5 实验，完整版，约 25 分钟
```

每个审计都在该实验锁定的源码快照上运行，并先用 lock 里的哈希校验快照。因此修改 `src/` 里的模型接入和命令行代码不影响审计，
而改动研究核心代码会让 CI 失败（见 [CONTRIBUTING.md](CONTRIBUTING.md)）。

`python examples/dialect_episode.py` 会在一个实验从未用过的生成式 API 方言里跑同一个回合：工具、字段和取值全部改名，
用整数版本号代替 ETag、用页码分页、以毫秒等待、状态码也不同，但服务和评分器不变（见 [docs/dialects.md](docs/dialects.md)）。

`resolvelab serve` 会打开本地工作台，里面是早期实验（v0.1–v0.3）的轨迹查看页面，见 [docs/demo.md](docs/demo.md)。

## 评测你自己的模型

```bash
resolvelab casedesk run --episode test-test_conflict_rate-07 --model ollama:qwen3:4b
resolvelab casedesk eval --pool dev --model ollama:qwen3:4b --output runs/qwen3-4b-dev.json
resolvelab casedesk run --episode dev-dev_conflict_injection-00 --model deepseek:deepseek-flash   # 需设置 DEEPSEEK_API_KEY，按调用量计费
resolvelab casedesk eval --pool dev --model openai:<model> --option base_url=http://localhost:8000/v1 --output runs/vllm-dev.json --workers 16
resolvelab casedesk eval --pool dev --model anthropic:claude-opus-5-5 --output runs/opus-dev.json   # 需 pip install "resolvelab[anthropic]"
```

所有模型看到的都是实验同一套提示、示范和工具接口；报告和轨迹格式与公开证据一致，中断后可续跑；`--workers N` 可同时跑 N 个回合。
支持本地 Transformers（`hf:`）、Ollama、OpenAI 兼容服务、DeepSeek 和 Claude。各选项以及哪些结果能和登记实验
直接比较，见 [docs/models.md](docs/models.md)。

## 工作原理

模型只能看到任务和工具返回；故障开关和期望状态都留在服务端。解码器只约束类型和枚举值，从不约束 ID、ETag
或下一步工具。老师是任务文本和工具返回的纯函数，因此可以为学习者到达的任意状态给出标注；只有当老师从该状态
继续完成并通过评分器时，这条标注才会保留。架构图和基准规格见 [英文 README](README.md#how-it-works) 与
[实验方案](docs/casedesk-v2-protocol.md)。

**作为强化学习环境**：`CaseDeskEnv` 以 `reset` / `step` / `state` 逐步暴露同一个服务，奖励来自评分器 v2
（稀疏、可验证），测试集需显式开启；测试保证它能逐一复现公开的模型轨迹。`python examples/casedesk_env_loop.py`
展示训练器会看到的奖励（开发集上老师为 1.0，随机策略为 0.0）。[环境接口说明](docs/environment.md)。

## 复现实验（单张 8 GB GPU）

先安装 CUDA 版 PyTorch，再从仓库根目录运行以下命令。

```bash
python -m pip install -e ".[dev]" -r requirements-training.txt
python scripts/run_casedesk_v2.py dev --v03-adapters <v0.3 的 .local 目录>
python scripts/lock_casedesk_v2.py
python scripts/run_casedesk_v2.py test --three-demo --v03-adapters <v0.3 的 .local 目录>
python scripts/analyze_casedesk_v2.py test --output .local/v04/analysis-test
```

## 后续方向

上面的实验都在同一个合成服务上进行。接下来的版本会让这套方法可以用在其他 API 上（[路线图](docs/roadmap.md)）：

- **0.6** 提供面向测试环境的 HTTP 故障注入代理，以及基于状态快照和请求日志的声明式评分。
  把 CaseDesk 放在代理后面，960 个适用的已发布测试回合全部复现了 grader v2 的判定
  （[设计与用法](docs/fault-proxy-design.md)）。另有持久化的幂等回执与崩溃、重启故障
  （[持久化恢复](docs/durable-recovery.md)），以及并行的模型评测。
- **0.7**提供严格校验、场景套件、逐条故障覆盖与并发操作者归因。对照全部 1,920 条历史动作，
  通过判定与主失败类别均一致。这项检查衡量评分一致性，不能用于推断新模型的成功率。
- **0.8**。在源码目录运行[固定前缀预实验](docs/handoff.md)或[双模型端到端交接实验](docs/relay.md)，在延迟提交、网络中断、时钟偏差与多仓补偿中分别检验五项执行器保护。[多主机实验](docs/continuity.md)中，权威查账与结构化交接在三轮配对测试中自主完成 282/288 条可恢复任务。新增任务上的第二次交接让这一数字从 96/96 降到 86/96。[三阶段实验](docs/chain.md)覆盖八种模型组合。只读交接主实验自主恢复 510/576 条，追加的对话式交接恢复 556/576 条，其中四种组合达到 95%。单台电脑上的两台虚拟机共运行 3,072 条分配路径，未观察到不安全结果或虚假成功。可[离线复核](docs/chain.md#replay-the-included-decisions)，无需 API 密钥。
  [新场景复验](docs/replication.md)在运行前将对话式交接定为主实验，六类新任务中八种组合各自主恢复 72/72 条。只读对照中四种组合为 72/72，另外四种为 60/72。执行器拦下了对照组的三次过期写入，1,728 条分配路径中未观察到不安全结果或虚假成功。原始推理共享前序决策，服务运行在同一物理机上。后续[双机回放](docs/replication.md#two-machine-replay)把库存服务移到独立笔记本，逐行结果和全部评分一致。

## 范围与局限

合成的、进程内的服务，接口已知：测试的是没见过的故障组合、记录和措辞，不是新工具、新领域或生产事故。只有一个
模型系列（Qwen3，训练 0.6B；1.7B 和三示范为基线）、三个种子、一轮 DAgger。两个关键组按行数对齐，不是按 token
数。老师是手写的规则，真实场景里很少有可随时查询的专家。结果在一张 RTX 4060 Ti 上测得，证据包公开了所有失败。

## 引用与致谢

引用方式见 [CITATION.cff](CITATION.cff)。所有公开数字都可以用上述文件复现。
受 [τ²-bench](https://github.com/sierra-research/tau2-bench) 和 [AIOpsLab](https://github.com/microsoft/AIOpsLab)
的可执行评测思路启发，但不复现它们的任务或分数。MIT 许可；模型遵守各自许可证。
