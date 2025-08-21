from __future__ import annotations
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Iterator, Optional, Any

import requests
import feedparser


# -------------------- Modelo común --------------------

@dataclass
class Item:
    natural_id: str
    title: str
    date: str                 # YYYY-MM-DD
    url: str                  # enlace HTML
    pdf_url: Optional[str]    # enlace PDF (si lo hay)
    summary: str


# -------------------- Utilidades robustas --------------------

def as_list(x: Any):
    """Devuelve [] si None, [x] si dict/str, o x si ya es list."""
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]

def safe_get(d: Any, key: str, default=None):
    """get seguro si d es dict; si no, devuelve default."""
    return d.get(key, default) if isinstance(d, dict) else default


# -------------------- Fetcher BOE (API Sumario) --------------------

class BOESumarioFetcher:
    """
    Cliente de la API oficial del BOE para sumarios por fecha:
    https://boe.es/datosabiertos/api/boe/sumario/{AAAAMMDD}
    - Se negocia JSON vía cabecera: Accept: application/json
    - La estructura puede variar (nodos como string/objeto/lista)
    """

    def __init__(self, base: str, timeout: int = 20):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _fetch_day(self, d: date) -> Iterable[Item]:
        ymd = d.strftime("%Y%m%d")
        url = f"{self.base}/{ymd}"
        try:
            r = requests.get(url, headers={"Accept": "application/json"}, timeout=self.timeout)
            if r.status_code != 200:
                # 404 (p.ej. algunos domingos) o 400 -> tratar como día sin docs
                return []
            data = r.json()
        except Exception:
            return []

        # Algunas respuestas traen raíz como {"data": {...}}, otras directamente.
        root = safe_get(data, "data", data)
        sumario = safe_get(root, "sumario", {})

        # Jerarquía típica (pero con variaciones de tipo):
        # sumario -> diario[] -> seccion[] -> departamento[] -> (epigrafe[] -> item) | item
        out: list[Item] = []
        for diario in as_list(safe_get(sumario, "diario", [])):
            if not isinstance(diario, dict):
                continue
            for seccion in as_list(safe_get(diario, "seccion", [])):
                if not isinstance(seccion, dict):
                    continue
                for depto in as_list(safe_get(seccion, "departamento", [])):
                    if not isinstance(depto, dict):
                        # a veces viene un string con el nombre del departamento
                        continue

                    # Items bajo epígrafe
                    for epi in as_list(safe_get(depto, "epigrafe", [])):
                        if not isinstance(epi, dict):
                            continue
                        for it in as_list(safe_get(epi, "item", [])):
                            if not isinstance(it, dict):
                                continue
                            titulo = safe_get(it, "titulo", "") or ""
                            ident = safe_get(it, "identificador", "") or ""
                            url_html = safe_get(it, "url_html", "") or ""
                            pdf_field = safe_get(it, "url_pdf")
                            # 'url_pdf' a veces es dict {'texto': '...'}, otras string
                            if isinstance(pdf_field, dict):
                                pdf_url = safe_get(pdf_field, "texto")
                            else:
                                pdf_url = pdf_field if isinstance(pdf_field, str) else None

                            out.append(Item(
                                natural_id=str(ident),
                                title=titulo,
                                date=f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
                                url=url_html,
                                pdf_url=pdf_url,
                                summary="",
                            ))

                    # Items directos bajo departamento
                    for it in as_list(safe_get(depto, "item", [])):
                        if not isinstance(it, dict):
                            continue
                        titulo = safe_get(it, "titulo", "") or ""
                        ident = safe_get(it, "identificador", "") or ""
                        url_html = safe_get(it, "url_html", "") or ""
                        pdf_field = safe_get(it, "url_pdf")
                        if isinstance(pdf_field, dict):
                            pdf_url = safe_get(pdf_field, "texto")
                        else:
                            pdf_url = pdf_field if isinstance(pdf_field, str) else None

                        out.append(Item(
                            natural_id=str(ident),
                            title=titulo,
                            date=f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
                            url=url_html,
                            pdf_url=pdf_url,
                            summary="",
                        ))

        return out

    def fetch_range(self, since: date, until: date) -> Iterator[Item]:
        cur = since
        while cur <= until:
            yield from self._fetch_day(cur)
            cur += timedelta(days=1)


# -------------------- Fetcher genérico RSS (CCAA/BOPs) --------------------

class RSSFetcher:
    def __init__(self, url: str, timeout: int = 20):
        self.url = url
        self.timeout = timeout

    def fetch_all(self) -> Iterable[Item]:
        fp = feedparser.parse(self.url)
        for e in fp.entries:
            title = e.get("title", "")
            link = e.get("link", "")
            # Fecha publicada/actualizada si la hay
            pub = None
            for key in ("published", "updated"):
                if key in e and e[key]:
                    pub = str(e[key])[:10]  # YYYY-MM-DD
                    break
            nat_id = getattr(e, "id", link)

            # Heurística de PDF
            pdf_url = None
            for lk in e.get("links", []) or []:
                href = (lk.get("href", "") or "").lower()
                typ = (lk.get("type", "") or "").lower()
                if href.endswith(".pdf") or "pdf" in typ:
                    pdf_url = lk.get("href")

            yield Item(
                natural_id=str(nat_id),
                title=title,
                date=(pub or "1970-01-01"),
                url=link,
                pdf_url=pdf_url,
                summary=getattr(e, "summary", "") or "",
            )
