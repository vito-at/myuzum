"""Ссылки на фото товаров Uzum.

Кабинет отдаёт полные ссылки вида https://images.uzum.uz/<ключ>/original.jpg, а официальный API —
иногда только ключ фото или адрес без схемы. Приводим всё к рабочей ссылке.
"""
import re

CDN = "https://images.uzum.uz"
_KEY = re.compile(r"^[a-z0-9]{12,40}$", re.I)


def uzum_image(value) -> str | None:
    if isinstance(value, dict):  # {"photoKey": ...} / {"photo": {...}}
        value = value.get("photoKey") or value.get("url") or value.get("high") or value.get("low")
    if not value or not isinstance(value, str):
        return None
    v = value.strip()
    if v.startswith(("http://", "https://")):
        v = v.replace("http://", "https://", 1)
        # https://images.uzum.uz/<ключ> без размера картинки не открывается — добавляем original.jpg
        m = re.fullmatch(r"https://images\.uzum\.uz/([a-z0-9]{12,40})/?", v, re.I)
        return f"{CDN}/{m.group(1)}/original.jpg" if m else v
    if v.startswith("//"):
        return "https:" + v
    if _KEY.match(v):
        return f"{CDN}/{v}/original.jpg"
    if v.startswith("images.uzum.uz/"):
        return "https://" + v
    return f"{CDN}/{v.lstrip('/')}"
