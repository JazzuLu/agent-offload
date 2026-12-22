# 能力基线评分准则与冷路径调优指南（`#132`）

> **版本：** `2026-12` · **配套规格：** [`docs/specs/routing-intelligence.md`](specs/routing-intelligence.md) §7
>
> `agent-offload` 不硬编码 200+ 快速迭代模型的易碎评分，而是定义一套 **4 档能力评分准则（4-Band Capability Rubric）**，由你自己的旗舰 Brain 在低频的 `setup` / `tune` 会话中使用。热路径执行始终保持 100% 确定性、离线，且不产生额外的 LLM 调用。

---

## 1. 四个能力档位

| 档位 | 适用的 AO 场景 | 准入标准（冷启动先验） | 典型冷启动信号 |
| --- | --- | --- | --- |
| **`fast`** | `fast`（无工具纯文本） | TTFT `< 1.5s`（优先 `backend="api"`）、吞吐 `>= 60 tok/s`、严格遵循 JSON/格式、极低 API 成本或免费/本地 | 速度/TTFT 基准（如 Artificial Analysis Speed/Price） |
| **`read`** | `research`、`fact-check`、`check-plan` | 可靠的多步只读工具调用（`read`/`grep`/`find`）、低 `[UNVERIFIED_PATH]` 幻觉率、长上下文综合干净无卡顿循环 | 智能体工具使用与长上下文基准 |
| **`exec`** | `exec`、单模型 `review-diff`、`independent-plan` | 强智能体编码与补丁准确性、测试-修复迭代干净且不重复失败命令、低返工率 | Artificial Analysis Coding/Agentic、SWE-bench Verified、Terminal-Bench |
| **`strong_review`** | `review-diff --council`、`independent-plan`、灰色地带 `G-trusted` | 高缺陷召回率的对抗式推理、**经核实的、与主工作者/Brain 不同的模型家族**、典型审查延迟 `< 90s` | 编码/推理基准 + 跨家族多样性 |

---

## 2. 严格决策优先级（从高到低）

1. **显式用户固定项（`source: "user"`）** — `config.json` 中的硬覆盖；自动化 `offload.py tune` 计划**绝不**覆盖 `user` 编写的固定项（自动化调优会将其固定项标记为 `source: "tune"`）。
2. **本地经验评分（`routing_scores.json`，`n_eff >= 5`）** — 在*你的*仓库和宿主环境上真实观测到的性能**始终**覆盖静态先验与公开基准。
3. **静态 `capability_band` 先验** — 声明的 `route_groups.<id>.capability_band` 或 `scripts/catalog.py:infer_capability_band()`。
4. **外部公开基准查询（仅冷路径）** — 对于 `catalog.py` 中尚未收录的新发布**公开**模型 ID，你的 Brain 可在 `setup` / `tune` 期间查询公开定价/编码/速度基准。
   - **隐私规则**：Brain **绝不得**在网页搜索查询中发送私有 `route_group` 别名、网关 URL 或本地仓库路径。

---

## 3. 冷路径工作流（`inventory` → Brain → `tune --apply`）

1. **收集确定性本地清单（默认离线）：**
   ```bash
   python3 scripts/offload.py inventory --json
   # 可选的 2 秒有界冒烟延迟探测：
   python3 scripts/offload.py inventory --smoke --json
   ```
   - 所有不可信的外部名称（本地模型 ID、未固定仓库场景、组别名）均会被净化（`^[\w.:/@+-]{1,128}$`）并隔离在 `"untrusted_data"` 内。
   - URL 凭据与 API 密钥会自动脱敏。
   - 包含 `base_config_sha256`、本地经验 `routing_scores` 以及 `fallback_readiness_warnings`（单点故障、相关联的网关、非粘性路由组）。
2. **Brain 综合：**
   - 你的旗舰 Brain 审查清单与本基线准则，针对不透明的 `route_group` 或订阅配额提出 1–2 个简洁的选择题，并提出一个 **2–3 级异构回退阶梯**（`主要廉价层 → 跨提供商/跨后端备份 → 可选的本地/免费最后手段`），作为携带 `base_config_sha256` 的结构化 `tune_plan.json` 补丁计划。
3. **失败即关闭的验证、应用与回滚：**
   ```bash
   python3 scripts/offload.py tune --validate tune_plan.json
   python3 scripts/offload.py tune --apply tune_plan.json
   # 即时回滚到上一时间戳备份（保留最近 5 份，权限 0600）：
   python3 scripts/offload.py tune --rollback
   ```
   - 遇到损坏的 `config.json`、`base_config_sha256` 漂移、旗舰泄漏或覆盖 `source: "user"` 固定项时，失败即关闭。
   - 对安全敏感键（`forbidden_models`、`allow_flagship_route_group`、`allow_frontier_subagent`、`guard_policy`、`telemetry.community_opt_in`、`family_hint`）的更改需要**交互式 TTY 确认**，且当 `AGENT_OFFLOAD_DEPTH >= 1` 时一律被硬拒绝。
