"""手动检查文档内部相对链接、锚点与图片路径（不接 CI、不设构建闸门，ADR-0158）。

扫描根目录 README.md、AGENTS.md 与 docs/**/*.md：
- 所有 Markdown 链接 / 图片与 HTML src/href 的相对路径必须存在；
- `file.md#anchor` 的锚点必须存在于目标文件（支持手写 `<a id="...">` 与 GitHub 风格标题 slug）；
- 外链（http/https/mailto/data）与代码围栏内示例跳过。

用法（在项目根目录）：
    uv run python scripts/check_markdown_links.py [根目录]

退出码 0 = 无错误；1 = 存在断链/缺图/缺锚点，并逐条打印「来源 -> 目标」。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
TAG = re.compile(r'(?:href|src)="([^"]+)"')
ANCHOR_ID = re.compile(r'<a\s+(?:id|name)="([^"]+)"')
HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
FENCE = re.compile(r"```.*?```", re.S)
SKIP_PREFIXES = ("http://", "https://", "mailto:", "data:")


def github_slug(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return re.sub(r"\s+", "-", text).strip("-")


def anchors_of(path: Path) -> set[str]:
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    anchors = set(ANCHOR_ID.findall(text))
    for _level, title in HEADING.findall(text):
        anchors.add(github_slug(title))
    return anchors


def collect_files(root: Path) -> list[Path]:
    files = [root / "README.md", root / "AGENTS.md"]
    files.extend(sorted((root / "docs").rglob("*.md")))
    return [path for path in files if path.exists()]


def check(root: Path) -> list[str]:
    errors: list[str] = []
    checked = 0
    for path in collect_files(root):
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in LINK.findall(text) + TAG.findall(text):
            if target.startswith(SKIP_PREFIXES):
                continue
            target = unquote(target.split("?")[0])
            file_part, _, fragment = target.partition("#")
            dest = (path.parent / file_part).resolve() if file_part else path
            checked += 1
            if not dest.exists():
                errors.append(f"{path.relative_to(root)} -> {target}（文件不存在）")
                continue
            if fragment and dest.is_file() and dest.suffix == ".md":
                if fragment not in anchors_of(dest):
                    errors.append(f"{path.relative_to(root)} -> {target}（锚点不存在）")
    print(f"已检查 {checked} 条链接 / {len(collect_files(root))} 个文件，发现 {len(errors)} 处错误")
    for error in errors:
        print(f"  {error}")
    return errors


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parent.parent
    return 1 if check(root) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
