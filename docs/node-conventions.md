# 节点体系约定

> 原文档章节：`TECHNICAL.md` §3。用户强制约定，与 GnssUAVApp `TestModuleLib` 一致。

## 构造注入声明（`TestModule` / `GBT43504_2023.py` 模式）

- 每个具体节点类在**自身的无参 `__init__`** 中，把完整声明通过
  `super().__init__(definition=NodeDefinition(...), help=...)` 传给基类 `StudioNode`，
  等价于 `TestModule` 的 `super().__init__(test_type=..., name=..., ...)`。
- `StudioNode.__init__(self, definition, *, help="")` 把声明存入 `self.definition`，并
  `self.NODE_NAME = definition.title`（实例遮蔽类属性，使新创建节点按声明标题命名）。
- 声明只存在于实例上（`self.definition`），**不得**放模块级全局变量，也不得拆成平行类属性。

## 允许保留的类属性（仅限框架契约或单类执行常量）

- `NODE_NAME` — NodeGraphQt 注册索引与 Tab 搜索按类级读取（`NodeItem` 注册必需）。
- `MEDIA_KIND`（输入族）/ `CHANNEL`（颜色族）— 被共享的 `classmethod execute` 读取的每类执行常量。
- `EXPORT_KIND` / `CACHE_FILENAME`（导出终端节点）— `ui/main_window_preview.py` 按类属性派生导出按钮
  分派与固定缓存保留，不再平行维护 kind 字符串集合/缓存文件名常量（关键 ADR-0051）。
- `PORT_COLORS` / `__identifier__` — 家族共享常量。

## 注册表与目录派生

- 唯一有序注册表：`NODE_CLASSES`（当前 40 个具体类）。
- 由于声明只在实例上，目录按 `TestModuleLib.get_all_test()` 的方式**实例化每个类一次**并记忆化
  （`_definitions_by_class()`），再派生：
  - `node_definitions()` — 目录（类别分组、按钮标题）；
  - `node_class_by_kind(kind)` — kind → 类（`create_node` 用）；
  - `definition_by_kind(kind)` — kind → 定义。
- 实测：目录构建（实例化 40 个节点）约 **57 ms**，缓存后 kind 查找约 **4 µs**；
  目录只在 QApplication 存在时调用（运行时安全）。
- 禁止平行注册表（`NODE_DEFINITIONS` / `NODE_TYPES_BY_KIND` / `NODE_HELP` 等历史形态已移除）。

## 族基类

- `InputNode` / `ManifestNode` / `SequenceNode` / `ColorAdjustmentNode` 只拥有共享行为
  （源解析、必填输入校验 `require_input`/`manifest`/`sequence`、通道类执行），无自身 `__init__`。
