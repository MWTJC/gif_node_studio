# 数值（2 个）

> [节点清单总览](README.md) · 分类 `NodeCategory.NUMBER`

数值端口（`PortType.NUMBER`，紫色）承载标量数值：可接素材输入节点的数值输出（宽度 / 高度 / 帧率）、数值常数与数值运算，也可接入带 `param` 绑定的参数输入端口（如 GIF 合成的「帧率」、导出/缩放/格式化节点的「%」、gifski 与生成型节点的「宽度」「高度」；连线优先于面板参数，ADR-0170 / ADR-0193）。数值节点不产生预览（`PanelSpec.no_preview`），结果见右侧「用法说明/元数据」面板。

| kind | 类 | 名称 | 端口（入 → 出） | 说明 |
|---|---|---|---|---|
| `number_constant` | `NumberConstantNode` | 数值常数 | — → 数值 | 输出面板设定的固定数值（`value`，数值框；范围 ±1000000）；无预览 |
| `number_math` | `NumberMathNode` | 数值运算 | A、B（数值） → 结果 | 两个数值端口按「运算」下拉计算：加(A+B) / 减(A-B) / 乘(A×B) / 除以(A÷B) / 取模(A mod B) / 最小(min) / 最大(max)（选项唯一源头 `core/options.py` 的 `MATH_OP`）；除数/取模除数为 0、输入未连接或结果非有限报清晰中文错误；无预览 |
