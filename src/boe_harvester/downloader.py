from __future__ import annotations
from datetime import date
from pathlib import Path
import requests
from tenacity import retry, wait_exponential, stop_after_attempt


@retry(wait=wait_exponential(multiplier=1, max=30), stop=stop_after_attempt(4))
def http_get(url: str, timeout: int = 20) -> bytes:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.content


def save_pdf(content: bytes, base_dir: Path, scope: str, date: str, natural_id: str) -> Path:
    y, m = date.split("-")[:2]
    outdir = base_dir / scope / y / m
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / f"{natural_id}.pdf"
    path.write_bytes(content)
    return path