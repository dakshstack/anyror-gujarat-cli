"""Taluka and village lists, fetched live and cached on disk (30 days)."""

from __future__ import annotations

import json
import time
from typing import Any

from .client import AnyRoRClient
from .config import Config
from .engine import FormWalker, _select_service, walk_location
from .services import get_service
from .text import transliterate

CACHE_TTL = 30 * 24 * 3600


def _cache_get(config: Config, key: str) -> Any | None:
    p = config.cache_dir / f"{key}.json"
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if time.time() - d.get("fetched_at", 0) > CACHE_TTL:
        return None
    return d


def _cache_put(config: Config, key: str, data: dict[str, Any]) -> dict[str, Any]:
    config.ensure_dirs()
    data["fetched_at"] = time.time()
    (config.cache_dir / f"{key}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def _opts(ctl) -> list[dict[str, str]]:
    return [{"code": o.value, "name": o.text, "name_latin": transliterate(o.text)}
            for o in ctl.real_options]


def _open(config: Config) -> FormWalker:
    client = AnyRoRClient(config)
    client.check_maintenance()
    walker = FormWalker.open(client, config.rural_url)
    _select_service(walker, get_service("vf7"))
    return walker


def talukas(config: Config, district: str, refresh: bool = False) -> dict[str, Any]:
    from .locations import resolve_district
    code, _ = resolve_district(district)
    key = f"talukas_{code}"
    if not refresh and (hit := _cache_get(config, key)):
        hit["cached"] = True
        return hit
    walker = _open(config)
    loc = walk_location(walker, code, None, None)
    data = {"district": loc["district"], "talukas": _opts(walker.require("ddlTaluka"))}
    out = _cache_put(config, key, data)
    out["cached"] = False
    return out


def villages(config: Config, district: str, taluka: str, refresh: bool = False
             ) -> dict[str, Any]:
    from .locations import resolve_district
    code, _ = resolve_district(district)
    walker = None
    # Resolve the taluka name to a code via the cached taluka list when possible.
    tl = _cache_get(config, f"talukas_{code}")
    tcode = None
    if tl:
        from .locations import resolve_option
        tcode, _ = resolve_option(taluka, [(t["code"], t["name"]) for t in tl["talukas"]],
                                  "taluka", f"anyror talukas --district {code}")
        key = f"villages_{code}_{tcode}"
        if not refresh and (hit := _cache_get(config, key)):
            hit["cached"] = True
            return hit
    walker = _open(config)
    loc = walk_location(walker, code, tcode or taluka, None)
    tcode = loc["taluka"]["code"]
    data = {"district": loc["district"], "taluka": loc["taluka"],
            "villages": _opts(walker.require("ddlVillage"))}
    out = _cache_put(config, f"villages_{code}_{tcode}", data)
    out["cached"] = False
    return out
