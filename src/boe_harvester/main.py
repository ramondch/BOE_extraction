from __future__ import annotations
from pathlib import Path
from datetime import date, datetime, timedelta
import argparse, yaml, os, logging
from string import Template
from dateutil.relativedelta import relativedelta
from tqdm import tqdm

from boe_harvester.sources import Sources
from boe_harvester.fetchers import BOESumarioFetcher, RSSFetcher
from boe_harvester.filtering import KeywordFilter
from boe_harvester.storage import DB, Document
from boe_harvester.downloader import http_get, save_pdf


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--sources", default="sources.yaml")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--since")  # acepta YYYY-MM-DD o YYYYMMDD
    grp.add_argument("--period", choices=["daily", "weekly", "monthly"])
    ap.add_argument("--until")   # acepta YYYY-MM-DD o YYYYMMDD
    # control de salida
    ap.add_argument("--no-filter", action="store_true", help="No aplicar filtro de keywords")
    ap.add_argument("--list-only", action="store_true", help="Listar ítems, no descargar")
    ap.add_argument("--debug", action="store_true", help="Logs de depuración por ítem")
    ap.add_argument("--log-level", choices=["DEBUG","INFO","WARNING","ERROR","CRITICAL"], default="INFO")
    ap.add_argument("--quiet", action="store_true", help="Modo silencioso (solo resumen final)")
    ap.add_argument("--no-progress", action="store_true", help="Ocultar barra de progreso")
    ap.add_argument("--force", action="store_true", help="Ignorar la deduplicación por BD (re-procesar todo).")
    ap.add_argument("--repair-files", action="store_true", help="Si el registro existe pero falta el PDF, re-descargarlo.")
    return ap.parse_args()


def _parse_date_any(s: str) -> date:
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Fecha inválida: {s}. Usa YYYY-MM-DD o YYYYMMDD.")

def expected_pdf_path(base_dir: Path, scope: str, date_iso: str, natural_id: str) -> Path:
    y, m, _ = date_iso.split("-")
    return base_dir / scope / y / m / f"{natural_id}.pdf"

def resolve_window(args, default_period: str):
    today = date.today()
    if args.since:
        since = _parse_date_any(args.since)
    elif args.period:
        if args.period == "daily":
            since = today - timedelta(days=1)
        elif args.period == "weekly":
            since = today - timedelta(days=7)
        else:
            since = today - relativedelta(months=1)
    else:
        if default_period == "daily":
            since = today - timedelta(days=1)
        elif default_period == "weekly":
            since = today - timedelta(days=7)
        else:
            since = today - relativedelta(months=1)
    until = _parse_date_any(args.until) if args.until else today
    if until < since:
        since, until = until, since
    return since, until


# ---------- expansión de ${...}, variables de entorno y ~ ----------
def _resolve_path(val, cfg):
    """Expande placeholders del YAML, variables de entorno y ~, y devuelve Path."""
    s = str(val)
    s = Template(s).safe_substitute({k: str(v) for k, v in cfg.items()})
    s = os.path.expandvars(os.path.expanduser(s))
    return Path(s)
# -------------------------------------------------------------------


def _setup_logging(args):
    # prioridad: --quiet > --debug > --log-level
    if args.quiet:
      level = logging.WARNING
    elif args.debug:
      level = logging.DEBUG
    else:
      level = getattr(logging, (args.log_level or "INFO").upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")
    return logging.getLogger("boe_harvester")


def main():
    args = parse_args()
    logger = _setup_logging(args)  # si no usas logger, cambia por prints

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    sources = Sources.load(args.sources)

    since, until = resolve_window(args, cfg.get("period_default", "daily"))
    kfilter = KeywordFilter(cfg.get("keywords_any", []), cfg.get("keywords_not", []))

    # --- Rutas y carpetas (con expansión de ${...} y entorno) ---
    data_dir    = _resolve_path(cfg.get("data_dir", "./data"), cfg)
    pdf_dir     = _resolve_path(cfg.get("pdf_dir", "${data_dir}/pdfs"), cfg)
    sqlite_path = _resolve_path(cfg.get("sqlite_path", "${data_dir}/boe_fevi.db"), cfg)
    data_dir.mkdir(parents=True, exist_ok=True)
    pdf_dir.mkdir(parents=True, exist_ok=True)
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    # helper local: ruta final del PDF (debe corresponderse con save_pdf)
    def expected_pdf_path(base_dir: Path, scope: str, date_iso: str, natural_id: str) -> Path:
        y, m, _ = date_iso.split("-")
        return base_dir / scope / y / m / f"{natural_id}.pdf"

    db = DB(sqlite_path=str(sqlite_path))

    # flags (seguros aunque aún no los tengas en parse_args)
    force  = getattr(args, "force", False)
    repair = getattr(args, "repair_files", False)

    total_new = 0
    for s in sources.items:
        db.upsert_source(s.name, s.scope)
        logger.info(f"Fuente {s.name} ({s.type})")

        fetched = 0
        matched = 0
        skipped_existing = 0

        if s.type == "boe_api_sumario":
            f = BOESumarioFetcher(base=s.base, timeout=cfg.get("http_timeout_s", 20))
            num_days = (until - since).days + 1
            cur = since
            for _ in tqdm(range(num_days), desc=f"{s.name} {since}→{until}",
                          disable=(args.quiet or args.no_progress)):
                for it in f._fetch_day(cur):
                    fetched += 1

                    # Filtro de keywords (salvo --no-filter)
                    if not (args.no_filter or kfilter.match(it.title, it.summary)):
                        if args.debug:
                            logger.debug(f"[NO-MATCH] {it.date} {it.natural_id} | {it.title}")
                        continue
                    matched += 1

                    already = db.exists_natural(s.name, it.natural_id)

                    # Reparación: registro existe en BD pero falta el PDF -> re-descargar solo el fichero
                    if already and repair and it.pdf_url:
                        pdf_path = expected_pdf_path(pdf_dir, s.scope, it.date, it.natural_id)
                        if not pdf_path.exists():
                            try:
                                content = http_get(it.pdf_url, timeout=cfg.get("http_timeout_s", 20))
                                path = save_pdf(content, pdf_dir, s.scope, it.date, it.natural_id)
                                logger.debug(f"[REPAIR] PDF {path}")
                            except Exception as e:
                                logger.warning(f"[ERR] REPAIR {it.pdf_url} -> {e}")
                        # en modo repair, no reinsertamos en BD ni seguimos flujo
                        continue

                    # Dedupe normal por BD (salvo --force)
                    if already and not force:
                        skipped_existing += 1
                        if args.debug:
                            logger.debug(f"[SKIP-EXISTS] {it.natural_id}")
                        continue

                    # Listado en seco
                    if args.list_only:
                        logger.info(f"[LIST] {it.date} {it.natural_id} | {it.title} | {it.pdf_url or '-'}")
                        continue

                    # Inserción en BD (si --force y ya existe, no reinsertamos para evitar UNIQUE)
                    doc = Document(
                        source=s.name, scope=s.scope, natural_id=it.natural_id,
                        title=it.title, date=it.date, url=it.url, pdf_url=it.pdf_url
                    )
                    if not already:
                        _id = db.add_document(doc)
                        if not _id:
                            # si falló (p.ej. UNIQUE), continuamos sin descargar
                            continue

                    # Descarga de PDF (si hay URL)
                    if it.pdf_url:
                        try:
                            content = http_get(it.pdf_url, timeout=cfg.get("http_timeout_s", 20))
                            path = save_pdf(content, pdf_dir, s.scope, it.date, it.natural_id)
                            logger.debug(f"[OK] PDF {path}")
                        except Exception as e:
                            logger.warning(f"[ERR] PDF {it.pdf_url} -> {e}")

                    total_new += 1
                cur += timedelta(days=1)

        elif s.type == "rss":
            f = RSSFetcher(url=s.url, timeout=cfg.get("http_timeout_s", 20))
            entries = list(f.fetch_all())
            for it in tqdm(entries, desc=f"{s.name} RSS",
                           disable=(args.quiet or args.no_progress)):
                fetched += 1

                if not (args.no_filter or kfilter.match(it.title, it.summary)):
                    if args.debug:
                        logger.debug(f"[NO-MATCH] {it.date} {it.natural_id} | {it.title}")
                    continue
                matched += 1

                already = db.exists_natural(s.name, it.natural_id)

                if already and repair and it.pdf_url:
                    pdf_path = expected_pdf_path(pdf_dir, s.scope, it.date, it.natural_id)
                    if not pdf_path.exists():
                        try:
                            content = http_get(it.pdf_url, timeout=cfg.get("http_timeout_s", 20))
                            path = save_pdf(content, pdf_dir, s.scope, it.date, it.natural_id)
                            logger.debug(f"[REPAIR] PDF {path}")
                        except Exception as e:
                            logger.warning(f"[ERR] REPAIR {it.pdf_url} -> {e}")
                    continue

                if already and not force:
                    skipped_existing += 1
                    if args.debug:
                        logger.debug(f"[SKIP-EXISTS] {it.natural_id}")
                    continue

                if args.list_only:
                    logger.info(f"[LIST] {it.date} {it.natural_id} | {it.title} | {it.pdf_url or '-'}")
                    continue

                doc = Document(
                    source=s.name, scope=s.scope, natural_id=it.natural_id,
                    title=it.title, date=it.date, url=it.url, pdf_url=it.pdf_url
                )
                if not already:
                    _id = db.add_document(doc)
                    if not _id:
                        continue

                if it.pdf_url:
                    try:
                        content = http_get(it.pdf_url, timeout=cfg.get("http_timeout_s", 20))
                        path = save_pdf(content, pdf_dir, s.scope, it.date, it.natural_id)
                        logger.debug(f"[OK] PDF {path}")
                    except Exception as e:
                        logger.warning(f"[ERR] PDF {it.pdf_url} -> {e}")

                total_new += 1

        else:
            logger.warning(f"Tipo {s.type} no implementado aún")
            continue

        logger.info(f"[STATS] fetched={fetched} matched={matched} skipped_existing={skipped_existing}")

    print(f"[DONE] Nuevos documentos: {total_new}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[INTERRUPTED] Cancelado por el usuario.")