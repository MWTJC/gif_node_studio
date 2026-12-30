# 节点库检索调研：节点多了怎么找（2026-12-18）

> 触发：左侧节点库 62 个节点 + 背景框 = 63 条按钮、11 个分类全展开，找节点只能滚动。
> 结论已落地为关键 ADR-0172（档位 1）；本文是选型依据与来源存档。

## 1. 现状数字（本仓实测）

| 项 | 数值 | 出处 |
|---|---|---|
| 节点总数 | 62 个 `StudioNode` + 背景框 = 63 条库按钮 | `nodes/registry.py` `NODE_CLASSES` |
| 分类分布 | 画面处理 18 / 序列处理 15 / 输出 8 / 输入 6 / 分析 5 / 通道处理 4 / 预格式化 2 / 数值 2 / 格式化 1 / 动效处理 1 / 背景 1 | `node_definitions()` 实跑计数 |
| 集中度 | 画面处理 + 序列处理 = 33/63 ≈ 52% | 同上 |
| 面板 | 280px 固定宽、单列整行按钮、11 个 `QGroupBox` 全部展开、无过滤框 | `ui/ui.py` `_build_node_library` |
| 滚动长度（估算） | 图标 36px → 行高约 46px；63 行 ≈ 2.9k px + 11 组头 ≈ 3.2k px ≈ 1080p 下 3.5–4 屏 | 估算 |
| 历史试验 | 曾改 2 列方形网格，使用效率不高，回退列表式（提交 `5c1faaf`） | `ui/widgets.py` `LibraryButton` docstring |

既有搜索：`actions.py` 的 `node.search`（快捷键 `Tab`，菜单栏「节点」与画布右键「节点」都有，工具栏 `TOOLBAR` 没放）→ `graph.toggle_node_search()` → NodeGraphQt 0.6.44 的 `TabSearchMenuWidget`：

- 匹配 = `'.*?'.join(key.lower())` 子序列正则，只对 `node_factory.names` 的 key（类级 `NODE_NAME` = 中文标题）匹配；无 kind / 帮助文本 / 分类 / 拼音 / 图标 / 收藏 / 最近使用；
- 触发要求 `viewer.underMouse()`；
- **Windows 上无法用系统输入法键入中文**：搜索框嵌在 `QMenu`（`Qt.Popup` 窗口）里，系统不给这类窗口分配输入法上下文；业内同样问题与修法见（CSDN：QLineEdit 在 QWidgetAction 中无法调用中文输入法；StackOverflow：Setting windowFlags to Popup disables windows IME；QWidget 文档：自绘文本控件需 `WA_InputMethodEnabled`）。

## 2. 同类产品怎么做（已交付产品的先例）

| 产品 | 入口 | 机制 |
|---|---|---|
| Node-RED | 左侧 Palette | 分类可点组头折叠；底部「全部折叠 / 全部展开」；顶部过滤输入框；折叠状态跨会话持久化（localStorage，PR #4634） |
| Nuke | Tab 菜单 | 部分名子串匹配（`dea` → `de` 开头含 `a`）；大小写参与；可搜菜单路径类目 `[Color]`；常用节点加权上浮；favorites 星标置顶 |
| TouchDesigner | Tab 菜单（OP Create Dialog） | 按 OP 族分组；输入名字即高亮；生成器 / 过滤器色阶不同 |
| Houdini | Find 对话框（`Ctrl+F` 或 `/`） | 过滤器语法：名字 / 类型 / 参数 / 注释 / 时间；`+` 必需、`-` 排除 |
| Blender | `Shift+A` / 端口拖线 / `Ctrl+F` | 添加菜单内含 Search；端口拖线即搜索创建（Link Drag Search）；`Ctrl+F` 是**在当前节点树中查找已有节点**（按名 / 端口标签 / warning / socket 值） |
| Substance Designer | Library 面板 | 左分类树 + 内容区搜索栏（搜索忽略分类选择）+ 缩略图 + 多选拖放 |
| ComfyUI | 左侧 Node Library + 节点搜索框 | 可搜索面板；顶部 Bookmarked 收藏区；Essentials / All 分 tab；NodeSearchBox 带过滤条件；设置控制是否搜到弃用 / 实验节点 |
| Unreal Blueprint | 右键菜单 / Find Results | 右键菜单带搜索；Find Results 多字段搜索（节点名 / 引脚名 / 注释 / 属性）；`UFUNCTION Keywords` 让节点可被同义词搜到 |
| Qt 通用 | — | `QSortFilterProxyModel` + `QTreeView`（`setRecursiveFilteringEnabled` / `setFilterRegularExpression` / `setAutoAcceptChildRows`）做「分类树 + 过滤保留父层级」；中文产品常补拼音全拼 / 首字母（如 `pinyin-match` 给 el-select 的用法） |

## 3. 路线与「我们 / 主流 / 差距」

| 维度 | 改造前 | 主流 | 差距 |
|---|---|---|---|
| 侧栏库过滤框 | 无 | Node-RED / Substance / ComfyUI 都有 | 缺 → **本轮补上** |
| 分类折叠 | 无（11 组全展开） | Node-RED：折叠 + 全部折叠 + 记忆 | 缺 → **本轮补上** |
| 快速添加搜索 | 有（Tab，子序列，仅中文标题） | Nuke 权重 + 收藏；ComfyUI 过滤条件 | 有但窄、入口不显眼 |
| 搜索语料 | 仅中文标题 | Unreal Keywords 元数据；ComfyUI 分类/来源 | 缺 kind / help / 分类 / 拼音 |
| 最近使用 / 收藏 | 无 | Nuke 权重与 favorites；ComfyUI Bookmarked | 缺 |
| 画布内查找已有节点 | 无 | Blender `Ctrl+F`、Houdini Find | 缺（另一类功能） |
| 拖线即搜索 | 无 | Blender Link Drag Search、ComfyUI | 缺（改动大） |

**机制聚类**：① 过滤输入框；② 可折叠分类 + 记忆 + 全部折叠/展开；③ 快速添加搜索（Tab / 弹窗）；④ 收藏 / 最近使用；⑤ 拖线即搜索；⑥ 视觉密度（已否决：2 列网格）。

## 4. 落地档位

| 档位 | 内容 | 状态 |
|---|---|---|
| 1 | 侧栏过滤框（标题子串、多词 AND、忽略大小写）+ 分类折叠 + 折叠记忆（`library/collapsed_categories`）+ 全部折叠/展开按钮 | 已实现：ADR-0172 |
| 2 | 搜索语料扩展（kind / help / 分类名 / 拼音首字母）+ 自建非 Popup 搜索弹窗替换 Tab（顺带修中文输入） | 待决策 |
| 3 | 收藏 / 最近使用置顶区；画布内「查找节点」 | 待决策 |
| 不做 | 换 `QTreeView` 重写整个库；双列方形网格；拖线即搜索 | — |

> **2026-12-30 更新（拍板）**：档位 2 的「自建非 Popup 搜索弹窗替换 Tab」**取消**——改为**废弃 NodeGraphQt Tab 弹窗**、`Tab` 键改绑侧栏检索框并把检索框补齐到可全程键盘添加节点（↑↓ / Enter / Esc）；搜索语料 = 标题 + 节点 `keywords`。设计见 [节点「检索关键词」属性与 Tab 检索改绑设计](node-search-keywords-design.md)。档位 3（收藏 / 最近使用 / 画布内查找）仍待定。

## 5. 来源

- Node-RED Palette 文档：<https://nodered.org/docs/user-guide/editor/palette/>（分类折叠、全部折叠/展开、顶部过滤输入框）
- Node-RED 折叠记忆 PR：<https://github.com/node-red/node-red/pull/4634>
- Nuke Tab Menu：<https://learn.foundry.com/nuke/content/getting_started/using_interface/tab_menu.html>
- Houdini Find items：<https://www.sidefx.com/docs/houdini/network/find.html>
- Blender 节点选择（Ctrl+F 查找当前树节点）：<https://docs.blender.org/manual/zh-hant/5.1/interface/controls/nodes/selecting.html>
- TouchDesigner OP Create Menu：<https://derivative.ca/UserGuide/OP_Create_Menu>
- Substance 3D Designer Library：<https://experienceleague.adobe.com/en/docs/substance-3d-designer/using/workspace/library/the-library>
- ComfyUI Node Library：<https://github.com/comfy-org/docs/blob/14b13d5ec7bd9cdac8b64628891534a0374b1676/interface/node-library.mdx>；ComfyUI 设置（节点搜索显示弃用/实验节点）：<https://docs.comfy.org/interface/settings/comfy>
- Unreal Blueprint Search：<https://dev.epicgames.com/documentation/en-us/unreal-engine/searching-in-blueprints-in-unreal-engine>
- Qt QSortFilterProxyModel：<https://doc.qt.io/qt-6/qsortfilterproxymodel.html>
- Popup 窗口无 IME 输入法上下文：<https://blog.csdn.net/LutionYoung/article/details/143016787>（QLineEdit 在 QWidgetAction 中无法调用中文输入法）、<https://stackoverflow.com/posts/69765632/timeline>（Setting windowFlags to Popup disables windows IME）
