"""Turn a result page into structured, LLM-friendly data.

The portal's result pages are mostly ASP.NET labels (``<span id="lbl...">``)
and GridView tables. The parser does not assume a fixed layout. It returns:

* ``fields``  - every non-empty label span, keyed by a readable id
* ``tables``  - every data table as headers + rows (rows as dicts when the
                header row is known)
* ``text``    - the visible text of the result area, line by line (the most
                robust thing to hand to a language model)
* ``links``   - document links (PDFs, scanned images)
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .webforms import Page

_CASCADE = re.compile(r"drpLandRecord|ddlDistrict|ddlTaluka|ddlVillage", re.I)
# Disclaimer watermark printed over records ("for information only, not for any
# other use"); it carries no data and confuses readers of ``text``.
_WATERMARK = re.compile(r"આ\s*વિગતો\s*માત્ર\s*જાણકારી\s*માટે\s*જ\s*છે|"
                        r"જેનો\s*બીજો\s*કોઈ\s*ઉપયોગ\s*કરવો\s*નહી")
_NOISE_IDS = re.compile(r"captcha|menu|footer|header|nav|lblVisitor|counter", re.I)


def _clean(s: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", s.replace("\xa0", " ")).strip()


def _cell_text(cell: Tag) -> str:
    for br in cell.find_all("br"):
        br.replace_with("\n")
    lines = [_clean(x) for x in cell.get_text().split("\n")]
    return "\n".join(x for x in lines if x)


def _readable_key(raw_id: str) -> str:
    key = re.split(r"[_$]", raw_id)[-1]
    key = re.sub(r"^(lbl|lb|txt|span|div)", "", key, flags=re.I)
    key = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", key).lower()
    return key or raw_id


def _result_root(soup: BeautifulSoup) -> Tag:
    for ident in ("ContentPlaceHolder1_divResult", "divResult", "ContentPlaceHolder1_pnlResult",
                  "printableArea", "divPrint", "ContentPlaceHolder1"):
        node = soup.find(id=ident)
        if isinstance(node, Tag):
            return node
    return soup.body or soup


def parse_tables(root: Tag, base_url: str) -> list[dict[str, Any]]:
    tables = []
    for t in root.find_all("table"):
        if t.find("select", attrs={"name": _CASCADE}):
            continue  # the search form itself
        rows = []
        for tr in t.find_all("tr"):
            if tr.find_parent("table") is not t:
                continue  # nested table row
            cells = tr.find_all(["td", "th"], recursive=False)
            if not cells:
                continue
            texts = [_cell_text(c) for c in cells]
            if any(re.search(r"Page\$\d+", a.get("href", "")) for a in tr.find_all("a")):
                continue  # GridView pager row
            rows.append((tr.find("th") is not None, texts))
        # Drop empty rows and divider rows such as "------ | ------".
        rows = [(h, r) for h, r in rows
                if any(r) and not all(re.fullmatch(r"[\s\-_=–—.]*", c) for c in r)]
        if len(rows) < 1 or max(len(r) for _, r in rows) < 2:
            continue
        header_idx = next((i for i, (h, _) in enumerate(rows) if h), None)
        if header_idx is None and len(rows) > 1:
            first = rows[0][1]
            if len(first) == len(rows[1][1]) and all(first) and \
                    not any(re.fullmatch(r"[\d૦-૯.,/\- ]+", c) for c in first):
                header_idx = 0
        table: dict[str, Any] = {"id": t.get("id", "")}
        if header_idx is not None:
            headers = rows[header_idx][1]
            body = [r for _, r in rows[header_idx + 1:]]
            table["headers"] = headers
            table["rows"] = [
                {(headers[i] if i < len(headers) and headers[i] else f"col_{i + 1}"): v
                 for i, v in enumerate(r)} if len(r) == len(headers) else {"cells": r}
                for r in body
            ]
        else:
            table["rows"] = [{"cells": r} for _, r in rows]
        table["row_count"] = len(table["rows"])
        links = [urljoin(base_url, a["href"]) for a in t.find_all("a", href=True)
                 if not a["href"].startswith("javascript")]
        if links:
            table["links"] = links
        tables.append(table)
    return tables


def parse_fields(root: Tag) -> dict[str, str]:
    fields: dict[str, str] = {}
    for tag in root.find_all(["span", "label"], id=True):
        if _NOISE_IDS.search(tag["id"]) or tag.find("table"):
            continue
        text = _cell_text(tag)
        if not text:
            continue
        key = _readable_key(tag["id"])
        if key in fields and fields[key] != text:
            n = 2
            while f"{key}_{n}" in fields:
                n += 1
            key = f"{key}_{n}"
        fields[key] = text
    return fields


def visible_text(root: Tag) -> str:
    clone = BeautifulSoup(str(root), "html.parser")
    for tag in clone.find_all(["script", "style", "noscript", "select", "option",
                               "input", "button", "nav", "header", "footer"]):
        tag.decompose()
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for blk in clone.find_all(["p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table"]):
        blk.append("\n")
    for td in clone.find_all(["td", "th"]):
        td.append(" | ")
    lines = []
    for line in clone.get_text().split("\n"):
        line = re.sub(r"(\s*\|\s*)+$", "", _clean(line))
        line = re.sub(r"^(\s*\|\s*)+", "", line)
        line = re.sub(r"(\s*\|\s*){2,}", " | ", line)
        line = _WATERMARK.sub("", line).strip(" |")
        if line:
            lines.append(line)
    return "\n".join(lines)


def parse_links(root: Tag, base_url: str) -> list[dict[str, str]]:
    out = []
    for a in root.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("javascript", "#", "mailto:")):
            continue
        if re.search(r"\.pdf|PDFView|\.jpe?g|\.png|\.tif|download|scan|document", href, re.I):
            out.append({"text": _clean(a.get_text(" ")), "url": urljoin(base_url, href)})
    for frame in root.find_all(["iframe", "embed", "object"]):
        src = frame.get("src") or frame.get("data")
        if src:
            out.append({"text": frame.name, "url": urljoin(base_url, src)})
    return out


def parse_result(page: Page) -> dict[str, Any]:
    root = _result_root(page.soup)
    title = page.soup.title.get_text(strip=True) if page.soup.title else ""
    data: dict[str, Any] = {
        "url": page.url,
        "title": title,
        "fields": parse_fields(root),
        "tables": parse_tables(root, page.url),
        "links": parse_links(root, page.url),
        "text": visible_text(root),
    }
    alerts = page.alerts()
    if alerts:
        data["messages"] = alerts
    return data


def merge_pages(first: dict[str, Any], more: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge paginated GridView results: rows of same-id tables are appended."""
    if not more:
        return first
    by_id = {t["id"]: t for t in first["tables"] if t.get("id")}
    for page in more:
        for t in page["tables"]:
            target = by_id.get(t.get("id"))
            if target is not None and target.get("headers") == t.get("headers"):
                target["rows"].extend(t["rows"])
                target["row_count"] = len(target["rows"])
        first["text"] += "\n" + page["text"]
    first["pages"] = 1 + len(more)
    return first
