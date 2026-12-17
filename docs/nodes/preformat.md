# 预格式化（2 个）

> [节点清单总览](README.md) · 分类 `NodeCategory.PREFORMAT`

解码前设定截取窗口（时间 / 帧位），多级串行合成（见[规格合成语义](../spec-composition.md)）。

| kind | 类 | 名称 | 端口（入 → 出） | 说明 |
|---|---|---|---|---|
| `time_trim` | `TimeTrimNode` | 时间截取 | 格式化清单 → 格式化清单 | 仅视频；起点 % slider + 持续秒数；起点帧预览；同模式合成 |
| `frame_trim` | `FrameTrimNode` | 帧位截取 | 格式化清单 → 格式化清单 | 起点 % slider + 持续帧数（int）；起点帧预览；同模式合成 |
