"""端口改名兼容：sanitize_session_data 把旧存档连线端口名改写到新端口名。

背景（ADR-0132）：多输入序列节点第一输入端口不显名、其余端口按作用改名
（分辨率源/长度源/追加物/叠加物）。NodeGraphQt 按端口名反序列化连线
（graph._deserialize 的 inputs().get(pname)，未命中静默丢线），因此加载前
必须重映射旧存档里的旧端口名。本测试直接构造旧存档会话字典并断言改写结果。
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.ui.session import sanitize_session_data

pytestmark = pytest.mark.decision("132")


class _DummyFactory:
    """无任何注册节点（走 unknown_types 记录分支，不影响端口重映射逻辑）。"""

    nodes = {}


def _session(nodes, connections):
    return {"nodes": nodes, "connections": connections}


def _conn(out_id, out_port, in_id, in_port):
    return {"out": [out_id, out_port], "in": [in_id, in_port]}


def test_port_rename_map_rewrites_old_connection_names():
    """四个改名节点：旧端口名在反序列化前被改写到新端口名。"""
    nodes = {
        "align_res": {"type_": "anime_gif.ResolutionAlignNode", "name": "分辨率统一"},
        "align_len": {"type_": "anime_gif.LengthAlignNode", "name": "序列长度统一"},
        "add": {"type_": "anime_gif.SequenceAddNode", "name": "序列相加"},
        "overlay": {"type_": "anime_gif.SequenceOverlayNode", "name": "序列叠加"},
        "src": {"type_": "anime_gif.BlankSequenceNode", "name": "空白序列"},
        "dst": {"type_": "anime_gif.ChannelMergeNode", "name": "RGBA 通道合并"},
    }
    data = _session(
        nodes,
        [
            # 分辨率统一旧连线：待处理 B 接「序列B」，基准 A 接「序列A」。
            _conn("src", "序列图片", "align_res", "序列B"),
            _conn("src", "序列图片", "align_res", "序列A"),
            # 长度统一旧连线：基准 A 接「序列A」。
            _conn("src", "序列图片", "align_len", "序列A"),
            # 相加旧连线：主序列 A 接「序列A」、被追加 B 接「序列B」。
            _conn("src", "序列图片", "add", "序列A"),
            _conn("src", "序列图片", "add", "序列B"),
            # 叠加旧连线：基础 A 接「序列A」、叠加 B 接「序列B」。
            _conn("src", "序列图片", "overlay", "序列A"),
            _conn("src", "序列图片", "overlay", "序列B"),
            # 对照：未改名端口（对齐的「序列B」= 第一端口仅隐藏显示）与
            # 其它节点的普通端口名保持原样；输出端点一律不动。
            _conn("dst", "序列图片", "align_res", "序列B"),
            _conn("dst", "R", "src", "格式化清单"),
        ],
    )
    report = sanitize_session_data(data, _DummyFactory())

    assert data["connections"][0]["in"][1] == "序列B"  # 未改名（仅隐藏显示）
    assert data["connections"][1]["in"][1] == "分辨率源"
    assert data["connections"][2]["in"][1] == "长度源"
    assert data["connections"][3]["in"][1] == "序列A"  # 主序列 A 内部名不变
    assert data["connections"][4]["in"][1] == "追加物"
    assert data["connections"][5]["in"][1] == "序列A"  # 基础序列 A 内部名不变
    assert data["connections"][6]["in"][1] == "叠加物"
    assert data["connections"][7]["in"][1] == "序列B"  # 对照行不动
    assert data["connections"][8]["out"][1] == "R"      # 输出端点不动
    assert data["connections"][8]["in"][1] == "格式化清单"
    # 四个改名节点均被当作未注册类型记录（空工厂下全部 6 个节点都未知，
    # 不影响端口改写路径）。
    assert len(report.unknown_types) == 6


def test_port_rename_leaves_unrelated_nodes_untouched():
    """未改名的节点/端口/未知类型不产生任何改写。"""
    nodes = {
        "gif": {"type_": "anime_gif.GifExportNode", "name": "GIF 合成"},
        "quant": {"type_": "anime_gif.ColorQuantizeNode", "name": "颜色量化（IM）"},
    }
    data = _session(
        nodes,
        [
            _conn("quant", "序列图片", "gif", "序列图片"),
            _conn("quant", "序列图片", "gif", "格式化清单"),  # 不存在的旧名也不误改
        ],
    )
    sanitize_session_data(data, _DummyFactory())
    assert data["connections"][0]["in"][1] == "序列图片"
    assert data["connections"][1]["in"][1] == "格式化清单"
    assert data["connections"][0]["out"][1] == "序列图片"
