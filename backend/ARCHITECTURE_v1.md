# Artalor v1 开发约定（Worker 必读）

本文件是 `v1` 分支多 worker 并行开发的**协作契约**。所有 worker 在动手前必须读它，
严格遵守文件归属边界，避免并发冲突。

> 分支：`v1`（从 `main` 拉出）。所有改动 commit 到 `v1`。
> 本地开发目录：`/home/tiger/artalor-run`（后端在 `backend/`，前端在 `frontend/`）。
> 密钥：项目根 `.token`（`replicate_api=` / `openai_api=`），**已被 .gitignore，禁止 commit**。

---

## 一、共享地基（w0，已完成，勿改）

### `backend/modules/infra/`  —— 可靠性基础设施
所有 worker 直接 import 使用，**不要重复造轮子**：

| 模块 | 导出 | 用途 |
|---|---|---|
| `retry.py` | `with_retries`, `retry_call`, `RetryConfig` | 指数退避重试；`RetryConfig.from_max_retries(cfg_val)` 消费配置里的 `max_retries` |
| `timeout.py` | `poll_until`, `PollTimeout`, `deadline_seconds` | 有界轮询，替代 `while True`；支持 `should_abort` 回调做协作式 stop |
| `ratelimit.py` | `provider_slot`, `get_semaphore`, `record_call`, `ProviderBudgetExceeded` | per-provider 并发信号量 + 调用预算 |
| `circuit_breaker.py` | `CircuitBreaker`, `get_breaker`, `CircuitOpenError` | provider 连续失败后快速熔断 |

用法示例（放在 tool 里包住一次外部调用）：
```python
from modules.infra import poll_until, PollTimeout, provider_slot, get_breaker, retry_call, RetryConfig

breaker = get_breaker("replicate")
breaker.before_call()
with provider_slot("replicate"):
    pred = retry_call(client.create_prediction, ..., retry_config=RetryConfig.from_max_retries(max_retries))
final = poll_until(
    poll_fn=lambda: client.get(pred.id),
    is_done=lambda p: p.status == "succeeded",
    is_failed=lambda p: p.status in ("failed", "canceled"),
    should_abort=stop_check,          # 协作式 stop
    status_of=lambda p: p.status,
    max_wait=600, interval=0.5,
)
breaker.record_success()
```

### `backend/run_test.sh`  —— 测试 harness
- `./run_test.sh` 从 `.token` 载入 key → 导出 `OPENAI_API_KEY`/`REPLICATE_API_TOKEN` → 在 `9004-9010`
  里挑空闲端口（**自动跳过被占用端口，含 9009**）→ IPv6 dual-stack 启动 → 健康检查。
- `./run_test.sh --stop` 停；`./run_test.sh --foreground` 前台跑。
- 选中的端口写在 `backend/.test_server_port`，PID 在 `backend/.test_server.pid`。
- **端口纪律：绝不 kill 不属于自己的进程/端口。** 9009 是外部 agent 的端口，任何脚本都不得触碰。

---

## 二、文件归属边界（防冲突，硬性约束）

| Worker | 方向 | **独占可写** | 只读参考，禁改 |
|---|---|---|---|
| **W1** 可靠性 | C | `modules/tools/*_gen.py`；`server.py` 的 **orchestration/threading 区**（`run_workflow`、`/api/stop`、`/api/rerun`、`/api/continue`、`running_workflows` 及其锁） | infra/、workflow 图结构、planner、frontend |
| **W2** 质量闭环 ★ | B | `domain_components/critics/`（新）；两个 `*_workflow_langgraph.py` 里**新增 critic 节点 + 其条件边**；`modules/nodes/` 里 critic 调用 hook | planner 节点内部逻辑（W3）、tools/（W1/W4） |
| **W3** Planner | A | `domain_components/analysis/*`、`domain_components/generation/*` | workflow 图的节点连边（W2）、tools/、server.py |
| **W4** 架构 | E | `modules/providers/`（新）；`modules/nodes/base_node.py`；`config/` | tools/*_gen.py 的**轮询/重试改造归 W1**，W4 只做 provider 接口+注册表+base_node 缓存+config |
| **W5** 前端 | D | `frontend/*`；`server.py` 的 **SSE/进度推送端点**（新增独立函数，勿碰 orchestration 区） | 其余后端 |

### server.py 分区（W1 与 W5 都会碰，务必只改自己那块）
- **W1 区**：`running_workflows` 定义与所有读写、`run_workflow`、`/api/stop`、`/api/rerun`、
  `/api/continue`、subprocess/thread 启动、per-task key 注入。
- **W5 区**：新增 SSE 端点（如 `/api/events/<task_id>`）+ 事件发布 helper。**新增函数**，不要重写 W1 区已有函数。
- 若必须改到对方区域：先在 commit message 里说明，尽量小改，避免大段重排导致 merge 冲突。

### 两个 `*_workflow_langgraph.py`（W2 与 W3 都关心）
- **W2 只加 critic 节点与其条件边**（`add_node('img_critic', ...)`、`add_conditional_edges(...)`），
  不改 planner 节点函数体。
- **W3 只改 planner 相关的 `domain_components/*`**，不碰图的连边。
- planner 节点在图里的注册名保持不变（`product_analysis`/`storyboard_design`/`segmented_monologue` 等），
  两边靠稳定节点名解耦。

---

## 三、通用工程规范

1. **每完成一个自洽改动就 commit 到 v1**，用 Conventional Commit：`feat(scope): ...` / `fix(scope): ...`
   / `refactor(scope): ...`。scope 用 `w1/w2/w3/w4/w5` 或模块名。
2. **禁止 commit**：`.token`、`.venv/`、`task_data/`、`projects/`、`__pycache__/`、`*.log`。
3. **导入必须 import-safe**：模块顶层不得有网络/文件副作用；新包都要有 `__init__.py`。
4. **每个新公共函数/类写 docstring + 类型标注**（跟 infra 风格一致）。
5. **改完自测**：`source backend/.venv/bin/activate` 后 `python -c "import server"` 必须通过；
   涉及 workflow 的改动跑 `python -c "import workflow_applications.advertisement.ad_creation_workflow_langgraph"`。
6. **默认测试模型**（功能测试用，勿改默认）：
   image=`google/nano-banana-pro`，video=`lucataco/wan-2.2-first-last-frame`，
   tts=`minimax/speech-02-hd`，bgm=`meta/musicgen`。
7. **产物评分/事件等新数据**尽量写进已有 asset metadata 落盘机制，不要另起数据库。
8. 目标：交付一个**专业、agent-centric 的视频创作 + 编辑平台**——质量自反馈、planner 会迭代、
   运行可靠可中断、前端进度实时可视、架构可扩展。

---

## 四、集成顺序（w6 负责）

`w0 ✓` → 并行 `w1 / w2 / w3 / w5` →（`w4` 在 `w1` 之后）→ `w6` 集成：
在 `v1` 上确认无冲突、可 import、server 正常启动 → 用 `.token` + 默认模型跑最小广告工作流端到端
（上传图→生成→产物校验+质量评分+SSE 进度→编辑器重生成）→ 修集成问题 → `mlx export` 部署公开 URL。
