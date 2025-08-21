from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
from datetime import datetime

from sqlalchemy import (
    create_engine, MetaData, Table, Column, Integer, String, DateTime, UniqueConstraint, insert, select
)
from sqlalchemy.engine import Engine


@dataclass
class Document:
    source: str
    scope: str
    natural_id: str
    title: str
    date: str           # YYYY-MM-DD
    url: str
    pdf_url: Optional[str]


class DB:
    def __init__(self, sqlite_path: str):
        # check_same_thread=False para evitar problemas si más adelante paralelizas
        self.engine: Engine = create_engine(f"sqlite:///{sqlite_path}", future=True, connect_args={"check_same_thread": False})
        self.meta = MetaData()

        self.documents = Table(
            "documents", self.meta,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("source", String, nullable=False),
            Column("scope", String, nullable=False),
            Column("natural_id", String, nullable=False),
            Column("title", String, nullable=False),
            Column("date", String, nullable=False),     # lo guardamos como texto ISO
            Column("url", String, nullable=False),
            Column("pdf_url", String, nullable=True),
            Column("created_at", DateTime, nullable=False, default=datetime.utcnow),
            UniqueConstraint("source", "natural_id", name="uq_source_natural")
        )

        self.sources = Table(
            "sources", self.meta,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("name", String, nullable=False, unique=True),
            Column("scope", String, nullable=False),
            Column("created_at", DateTime, nullable=False, default=datetime.utcnow),
        )

        self.meta.create_all(self.engine)

    # ---------------- helpers ----------------

    def upsert_source(self, name: str, scope: str) -> int:
        with self.engine.begin() as conn:
            # intenta insertar; si ya existe (unique), ignora
            try:
                res = conn.execute(insert(self.sources).values(name=name, scope=scope, created_at=datetime.utcnow()))
                return int(res.inserted_primary_key[0])
            except Exception:
                # ya existente u otro motivo: devolvemos -1
                return -1

    def exists_natural(self, source: str, natural_id: str) -> bool:
        with self.engine.begin() as conn:
            q = select(self.documents.c.id).where(
                (self.documents.c.source == source) &
                (self.documents.c.natural_id == natural_id)
            ).limit(1)
            res = conn.execute(q).first()
            return res is not None

    def add_document(self, doc: Document) -> Optional[int]:
        try:
            with self.engine.begin() as conn:
                res = conn.execute(insert(self.documents).values(
                    source=doc.source,
                    scope=doc.scope,
                    natural_id=doc.natural_id,
                    title=doc.title,
                    date=doc.date,
                    url=doc.url,
                    pdf_url=doc.pdf_url,
                    created_at=datetime.utcnow(),
                ))
                inserted_id = res.inserted_primary_key[0]
                return int(inserted_id) if inserted_id is not None else None
        except Exception as e:
            print(f"[DB-ERR] add_document({doc.natural_id}) -> {e}")
            return None
