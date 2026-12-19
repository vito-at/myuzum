"""Расширение Chrome собирается из web/extension — проверяем, что пакет цельный (манифест читается, файлы на месте)."""
import json
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parents[2] / "web" / "extension"


@pytest.mark.skipif(not EXT.exists(), reason="папки расширения нет рядом (например, внутри docker-образа)")
def test_extension_package_is_valid():
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["version"].count(".") == 2
    files = [manifest["background"]["service_worker"], manifest["options_page"], manifest["action"]["default_popup"],
             *[js for cs in manifest["content_scripts"] for js in cs["js"]], *manifest["icons"].values()]
    for f in files:
        assert (EXT / f).is_file() and (EXT / f).stat().st_size > 0, f
    for perm in ("webRequest", "storage", "alarms", "scripting"):
        assert perm in manifest["permissions"]
    assert "https://api-seller.uzum.uz/*" in manifest["host_permissions"]
