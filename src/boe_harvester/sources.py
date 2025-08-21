from __future__ import annotations
from importlib.resources import path
import yaml
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Literal, Optional


Scope = Literal["national", "autonomic", "provincial"]
Type = Literal["boe_api_sumario", "rss", "json_api"]


class Source(BaseModel):
    name: str
    scope: Scope
    type: Type
    base: Optional[str] = None
    url: Optional[str] = None
    pdf_resolver: Optional[str] = None
    pdf_link_pattern: Optional[str] = None
    query_params: dict | None = None
    date_param: Optional[str] = None


class Sources(BaseModel):
    items: List[Source]

    @classmethod
    def load(cls, path: str | Path) -> "Sources":
        data = yaml.safe_load(Path(path).read_text())
        return cls(items=[Source(**x) for x in data])
