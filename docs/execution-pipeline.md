# 执行链路

1. UI 线程构建**纯执行计划**：`(node_id, 具体类, params, upstream 引用)`（`ui/ui.py` 执行区段的 `_execution_plan`）。`upstream` 条目形如 `(来源, 引用, 输出端口名, 参数覆盖)`：`来源` 为 `planned`（同计划上游）/`value`（已缓存产物）/`none`（未连接占位）；`参数覆盖` 为 `None` 或 `(参数名, 是否整数, min, max)`——来自 `PortDefinition.param` 的连线覆盖声明（UI 线程解析定义后下发，工作线程不反查定义，ADR-0170）。构计划时同时做 Kahn 拓扑校验，环形连接（反馈回路）直接抛中文 `ValueError`（NodeGraphQt 0.6.44 的程序化建线/存档反序列化不查环）。
2. `AsyncExecutionWorker.submit_steps` 编排协程（GUI 线程，QtAsyncio 运行中循环）把重活经守护线程池按序执行 `具体类.execute(inputs, params, backend.for_node(node_id))`；`_execute_step` 解析输入后按条目里的参数覆盖写入参数副本（`_coerce_port_number`：非有限值报错、整数取整、越界钳制；未连接/端口值为 `None` 回落面板参数，模型属性不动，面板对应参数行置灰由 `_sync_port_overrides` 同步）；执行期间 `backend` 通过注入的 `progress_callback` 把 `(fraction, label)` 经 `progress` 信号上报 UI。
3. 每步发出 `step_started` / `step_succeeded`，UI 线程立即应用产物、`show_preview`、`set_sequence_frames`、状态与耗时；节点库底部共用进度条由 `progress` 信号驱动（fraction 为 `None` 时进度条走忙动画、文本进独立标签——QProgressBar 忙模式下 `text()` 恒空，label 无法经 format 显示，见关键 ADR-0057）。
   - 输出元数据（`describe_output`，可能探测大 GIF）在**工作线程**计算并随 `TimedResult.metadata` 返回，
     不阻塞 UI，且计入该步骤「上次运行耗时」。
4. 脏传播：参数/连线变化 → 下游全部 `dirty`；`run_to` 只跑脏祖先（`order = [n for n in _ancestors(node) if n.dirty]`），没有单独的「跑脏链路」入口。
   - **手动运行**（节点面板 ▶ 按钮）：`run_to(node, clear_preview=True)`，提交前先清空执行链上各节点预览框；
   - **自动模式**（工具栏「自动」）：仅执行到**用户当前调整的节点**为止（不再联动下游）；全局限频每秒最多 3 次（挂起队列 + 单次 QTimer）；**节点报错时不弹窗警告、不关闭自动模式**——错误由底部状态栏显示，节点面板标记 error（用户需求，关键 ADR-0050）；
   - **手动启用自动模式时**：立即把全部脏节点的链末端排队执行（启动即开始自动运行）；
   - **删除已连接节点时**：执行链中任何脏节点声明了输入端口却无连线则跳过本次自动运行（不报「节点无输入」），重新连线后自动恢复。
5. 失败：`failed` 信号 + 状态置 `error`；不清除上次成功产物；自动模式下报错不弹窗、不关闭自动模式（报错由底部状态栏显示），手动运行仍弹窗（关键 ADR-0050）。
6. **重跑清理旧缓存**：节点由脏状态重新运行时，`_execute_step` 在执行前快照该节点工作区顶层条目
   （`backend.snapshot_workspace`），执行成功后删除快照中的旧产物（`backend.clear_previous_run`，
   尽力而为、删除失败不中断运行），仅保留被本次运行原地覆盖的固定文件（gif_export 的 `preview.gif`）；
   新产物均为随机 job 目录，不会与旧缓存冲突。失败时旧缓存保留（上次成功产物仍可显示）。

## 运行链路（时序）

```mermaid
sequenceDiagram
    participant UI as MainWindow（GUI 线程）
    participant W as AsyncExecutionWorker（QtAsyncio 循环）
    participant P as 守护线程池
    participant B as MediaBackend（for_node）
    UI->>W: submit_steps(request_id, plan, _execute_step)
    loop plan 中每个 step（拓扑序）
        W->>UI: step_started(request_id, node_id)
        W->>P: 线程池执行 _execute_step(step, produced, progress)
        P->>B: backend.for_node(node_id, progress_callback)
        P->>P: node_class.execute(inputs, params, backend)
        B-->>UI: progress(fraction, label) → 底部进度条
        P->>B: snapshot_workspace → 成功后 clear_previous_run（删上次旧产物）
        P-->>W: TimedResult(result, metadata, elapsed)
        W->>UI: step_succeeded(request_id, node_id, timed_result)
        UI->>UI: 应用产物 · show_preview · 帧滑条 · 状态/耗时
    end
    alt 某步抛错
        W->>UI: failed(request_id, message)
        UI->>UI: 状态 error，保留上次成功产物，自动模式下不弹窗
    end
```

- `step_succeeded` 携带 `TimedResult(result, elapsed, metadata)`：输出元数据（`describe_output`，可能探测大 GIF）在线程池内计算，不阻塞 GUI 线程，并计入该步耗时。
- 单步看门狗超时 → `watchdog_timeout` + `failed`（提示查 `logs/faulthandler.log`）；停止运行走 `cancelled`。
- `worker.busy` 时 `run_to` 直接返回并在状态栏提示「已有任务运行中」；节点面板的 ▶ 键在忙时改作「停止」。

## 脏传播与触发（流程图）

```mermaid
flowchart TB
    CHG["触发写入口（ui/ui.py）：_params_changed（参数改变）<br/>_on_connection_changed（连线建立/断开，含删除上游后的端口断开）<br/>_ctx_clear_connections（清空连线）· 撤销/重做后的模型→面板同步"] --> MARK["_mark_dirty(node)<br/>对 _downstream(node) 逐个：revision += 1<br/>dirty = True · set_status(dirty)"]
    MARK --> HOW{"谁发起运行"}
    HOW -->|"手动 ▶（节点面板运行按钮）"| R1["run_to(node, clear_preview=True)"]
    HOW -->|"自动模式开启"| R2["_request_auto_run(node)<br/>挂起队列 + 单次 QTimer（全局限频 1/3 s）"]
    R1 --> ORD["order = [n for n in _ancestors(node) if n.dirty]<br/>只跑脏祖先，按拓扑序"]
    R2 --> ORD
    ORD --> EMPTY{"order 为空?"}
    EMPTY -->|"是"| SKIP["直接刷新预览，不提交任务"]
    EMPTY -->|"否"| PLAN["_execution_plan(order)<br/>端口类型校验 · 多输出按端口名取分支<br/>未连接输入端口占位 none"]
    PLAN --> SUB["worker.submit_steps(request_id, plan, _execute_step)<br/>worker.busy 时状态栏提示「已有任务运行中」"]
    SUB --> DONE["逐步 step_succeeded → 应用产物 · 预览 · 帧滑条<br/>节点 dirty=False · 状态 clean"]
    SUB --> FAIL["任一步失败 → failed(request_id, message)<br/>状态 error · 保留上次成功产物"]
```

- 脏传播对每个下游节点逐个执行：`revision += 1`、`dirty = True`、状态角标置 `dirty`；撤销/重做后「模型 → `node.params` → 面板控件」的对齐也走同一个 `_mark_dirty` 入口。
- 自动模式的挂起队列不改节点状态：单次 `QTimer` 到点由 `_flush_auto_run` 取队首 `run_to(node)`（`worker.busy` 时 60 ms 后重试，限频 `AUTO_MIN_INTERVAL = 1/3 s`）。
