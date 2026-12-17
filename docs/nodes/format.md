# 格式化（1 个）

> [节点清单总览](README.md) · 分类 `NodeCategory.FORMAT`

全图唯一的「清单 → 序列」解码口：把清单解成 RGBA PNG 帧，按 `scale_percent` 解码分辨率。

| kind | 类 | 名称 | 端口（入 → 出） | 说明 |
|---|---|---|---|---|
| `format` | `FormatNode` | 格式化 | 格式化清单 → 序列图片 | 分辨率%；产物为图片序列（不含帧率信息）；帧滑动预览 |
