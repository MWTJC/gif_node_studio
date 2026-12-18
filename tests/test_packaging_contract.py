"""打包契约（ADR-0164 体积裁剪 / ADR-0165 PE 版本资源）。

守护的是「入口头注释 + CI 注入 + Inno 版本资源」这几处唯一事实源：
- 裁剪项必须写在 `src/gif_node_studio/__main__.py` 的 `# nuitka-project:` 头里
  （编译契约随源码走，`docs/packaging.md` 记录原因与实测收益）；
- CI 必须按 tag 覆盖 PE 的 file/product version（源码里是 0.0.0.0 占位）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENTRY = ROOT / "src" / "gif_node_studio" / "__main__.py"
WORKFLOW = ROOT / ".github" / "workflows" / "win-release-gitea.yml"
INNO = ROOT / "scripts" / "innoSetup.iss"

# 公开镜像按 scripts/public_sync.py 的排除表不含私有 CI workflow 与安装器脚本，
# 这两条契约只在私有仓可验；镜像上跳过（ADR-0174）。
IS_PUBLIC_MIRROR = not WORKFLOW.exists() or not INNO.exists()

pytestmark = pytest.mark.decision("164", "165")


def _nuitka_options() -> list[str]:
    prefix = "# nuitka-project:"
    options: list[str] = []
    for line in ENTRY.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            options.append(stripped[len(prefix):].strip())
    return options


def test_nuitka_header_keeps_trim_options() -> None:
    options = _nuitka_options()
    joined = "\n".join(options)

    # ADR-0164：排除 qpdf/qt6pdf、PIL AVIF、styles/tls 插件族，不再把源码 .py 复制进 dist
    assert "--noinclude-dlls=*qpdf.dll" in options
    assert "--noinclude-dlls=*qt6pdf.dll" in options
    assert "--noinclude-dlls=*qdirect2d.dll" in options
    assert "--noinclude-dlls=*qminimal.dll" in options
    assert "--nofollow-import-to=PIL._avif" in options
    assert "--noinclude-qt-plugins=styles" in options
    assert "--noinclude-qt-plugins=tls" in options
    assert "img_resource_rc.py" not in joined, "img_resource_rc.py 已编译进 exe，不应再作为数据文件复制"


def test_upx_plugin_stays_disabled() -> None:
    options = _nuitka_options()

    # ADR-0165：去掉 UPX（首启解包/加壳误报面；同源码 A/B 下安装包反而更小、启动显著更快）
    plugins = [opt for opt in options if opt.startswith("--enable-plugin=")]
    assert plugins == ["--enable-plugin=pyside6"], plugins


def test_nuitka_header_has_pe_version_metadata() -> None:
    joined = "\n".join(_nuitka_options())

    # ADR-0165：PE 版本资源（此前 CompanyName/FileVersion 等全空）
    assert "--company-name=mwtjc" in joined
    assert '--product-name="GIF Node Studio"' in joined
    assert '--file-description="GIF Node Studio"' in joined
    assert "--file-version=" in joined
    assert "--product-version=" in joined
    assert "--copyright=" in joined


@pytest.mark.skipif(IS_PUBLIC_MIRROR, reason="私有 CI workflow 不进公开镜像（ADR-0174）")
def test_ci_injects_tag_version_into_nuitka_header() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")

    # ADR-0165：CI 生成 version_info.py / 改写 iss 后，同步改写入口的 file/product version
    assert "__main__.py" in workflow
    assert "--file-version=" in workflow
    assert "--product-version=" in workflow


@pytest.mark.skipif(IS_PUBLIC_MIRROR, reason="安装器脚本不进公开镜像（ADR-0174）")
def test_inno_installer_has_version_info() -> None:
    inno = INNO.read_text(encoding="utf-8")

    # ADR-0165：安装包 exe 自身也带版本资源
    for key in (
        "VersionInfoCompany=",
        "VersionInfoDescription=",
        "VersionInfoProductName=",
        "VersionInfoProductVersion=",
        "VersionInfoTextVersion=",
        "VersionInfoCopyright=",
    ):
        assert key in inno
