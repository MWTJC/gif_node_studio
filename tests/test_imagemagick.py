from pathlib import Path

from anime_gif_node_studio.imagemagick import configure_imagemagick


def test_configure_prefers_new_dll_install(monkeypatch):
    monkeypatch.delenv("MAGICK_HOME", raising=False)
    runtime = configure_imagemagick([Path(r"<programs-dir>\ImageMagick-7.1.1-Q16-HDRI")])
    assert runtime.home == Path(r"<programs-dir>\ImageMagick-7.1.1-Q16-HDRI")
    assert runtime.wand_available
    assert runtime.magick_executable.name.lower() == "magick.exe"
