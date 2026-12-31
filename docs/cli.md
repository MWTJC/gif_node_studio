# 命令行模式（CLI）与方案 JSON 约定

> 相关决策：ADR-0190（CLI 模式）、ADR-0199（节点目录导出与本文档）。

## 入口与参数

打包后：`GIF Node Studio.exe --cli ...`；开发态：`PYTHONPATH=src uv run python -m gif_node_studio --cli ...`。

| 参数 | 说明 |
|---|---|
| `--cli` | 进入命令行模式（无其它参数时打印 CLI 帮助后退出 0） |
| `--version` | 打印版本后退出 0 |
| `--catalog [PATH]` | 导出节点目录 JSON：不接 PATH（或 `-`）打印到 stdout，给 PATH 写入文件；完成后退出（不执行方案） |
| `--solution JSON` | 执行单个方案（可重复） |
| `--solutions PATH ...` | 执行多个方案文件，或目录（非递归、按文件名排序取 `*.json`） |
| `--cache DIR` | **配合方案时必填**：本次运行的缓存根；CLI 在其下自建 `cli_<时间戳>_<pid>/` 运行目录，不清空根已有内容 |

- 退出码：`0` 全部成功 / `1` 有方案失败（或运行时缺失）/ `2` 用法错误。
- 单个方案失败（坏 JSON、缺输出节点、执行抛错、含未知节点类型）→ 记 `logs/cli.log` 并打印 `[失败] <path>：<原因>`，继续下一个方案；成功方案的工作区子目录自动清理，失败方案保留并在输出写明路径。
- 无头执行：`QT_QPA_PLATFORM=offscreen`；节点定义 / 反序列化 / 执行计划与 GUI 同一条链（`runner.plan`）。

## 方案 JSON 约定

方案文件 = NodeGraphQt 会话的**最小可用形态**（与 GUI「保存方案」同格式，但可只写必要字段）：

```json
{
  "nodes": {
    "frames": {"type_": "anime_gif.BlankSequenceNode", "name": "空白序列",
               "custom": {"img_width": 256, "img_height": 128, "frames": 8, "key_color": "#000000"}},
    "invert": {"type_": "anime_gif.InvertNode", "name": "反相", "custom": {}},
    "gif":    {"type_": "anime_gif.GifExportNode", "name": "GIF 合成", "custom": {"fps": 12.0}},
    "out":    {"type_": "anime_gif.PathExportNode", "name": "输出到路径",
               "custom": {"output_path": "D:/out/demo.gif"}}
  },
  "connections": [
    {"out": ["frames", "序列图片"], "in": ["invert", "序列图片"]},
    {"out": ["invert", "序列图片"], "in": ["gif", "序列图片"]},
    {"out": ["gif", "格式化清单"], "in": ["out", "格式化清单"]}
  ]
}
```

规则：

- `nodes` 的键是任意唯一字符串 id（文件里自洽即可）；`type_` = 节点目录 `nodes` 的键（`anime_gif.<类名>`）；`name` 可选；`custom` = 参数名 → 取值。
- `connections` 每项 `{"out": [源节点 id, 输出端口名], "in": [目标节点 id, 输入端口名]}`，端口名见节点目录的 `inputs` / `outputs[].name`。
- **参数取值**：数值参数写数字；勾选框写 `true/false`；下拉参数写**显示标签**（`params[].choices` 里的字符串，不是机器键）；颜色写 `#rrggbb` 字符串；文件/目录参数写路径字符串。
- 缺失的参数回落节点默认值；未知参数键被丢弃并记 warning；下拉取值不在 `choices` 内回落默认值并记 warning。
- **参数必须写在 `custom` 顶层**（反序列化只认这里的键）。只写 GUI 存档的嵌套副本
  `custom: {"node_parameters": {...}}` 也会被读出来（加载时把嵌套里允许的键提升到
  顶层并记 warning，ADR-0208）——两种写法都能跑；嵌套里的未知键不参与提升。
- 执行只触发「输出到路径」节点（`kind = "path_export"`），每个目标各自跑其祖先链（共享祖先只执行一次）；方案**必须**至少含一个 `path_export`，且 `custom.output_path` 必填。
- `output_path` 不得位于 `--cache` 根目录之下（会被判失败）。
- `graph` 块、节点坐标/尺寸、颜色/字体等纯 UI 字段均可省略（自动默认）。

## 节点目录（`--catalog`）

`--cli --catalog` 输出 JSON（`--catalog catalog.json` 写文件），由注册表唯一来源（`nodes/catalog.py`）实时生成，含：

- 顶层：`format`（目录版本）、`generator`（版本号）、`notes`（方案 JSON 约定，即本文件规则的机器可读版）、`nodes`。
- 每个节点：`type_`、`kind`、`title`、`category`、`keywords`、`help`、`inputs[]`、`outputs[]`（`name/type/show_name`，输入端口另带 `param` = 连到该数值端口时被覆盖的参数名）、`params[]`、`panel`。
- 每个参数：`name`、`label`、`type`（`int/float/bool/choice/color/file/takeover`）、`default`；`int/float` 带 `minimum/maximum`（`float` 另带 `decimals`，及 `widget`）；`choice` 带 `choices`（显示标签）与 `options`（`label/key` 对照）；`file` 带 `dialog/filter`；带互斥规则的附 `enabled_when`；`takeover` 是面板控件接管的参数声明（`owned/linked/data_source`），不要写进 `custom`。

### 大模型/脚本用目录生成方案的推荐流程

1. 跑 `--cli --catalog`，以其中的 `notes` 为规则、`nodes` 为可用积木（不要凭记忆猜类名/参数名/端口名）。
2. 选链：输入类节点（视频输入/静态图片序列输入/GIF 输入/空白序列/渐变色序列）→（预格式化：时间截取/帧位截取 → 格式化）→ 处理节点（画面/序列/动效/通道）→ 输出类节点（GIF 合成/WebP/APNG/ICO/序列输出）+ `path_export`。
3. 按目录填 `custom`（choice 用 `choices` 里的标签）与 `connections`（端口名照抄目录），写方案 JSON。
4. 运行：`--cli --cache <临时目录> --solution plan.json`，看退出码/输出；失败细节在 `logs/cli.log`。

## 示例：手写最小方案已实测可跑

上述示例形态（只有 `nodes`/`connections`，无 `graph` 块与坐标）已实测经 `--cli` 执行成功：`空白序列 → 反相 → 输出到路径` 写出 `frame_000000.png`、`frame_000001.png`（`tests/test_cli_catalog.py`、`tests/test_cli.py`）。
