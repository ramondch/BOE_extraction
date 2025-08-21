from __future__ import annotations
import re
import unicodedata

def _strip_accents(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))

def _norm(s: str) -> str:
    return _strip_accents(s).lower().strip()

def _stem_to_pattern(stem: str) -> re.Pattern:
    r"""
    Convierte un término en patrón robusto por raíces, normalizando y admitiendo sufijos.
    Ejemplos de patrón final:
      'fotovoltaic' -> \bfotovoltaic\w*\b
      'autorizacion administrativa' -> \bautorizacion\w*\s+administrativa\w*\b
    """
    words = [_norm(w) for w in stem.split() if w.strip()]
    if not words:
        return re.compile(r"(?!)")
    parts = [re.escape(w) + r"\w*" for w in words]
    pat = r"\b" + r"\s+".join(parts) + r"\b"
    return re.compile(pat, flags=re.IGNORECASE)

class KeywordFilter:
    def __init__(self, include_any: list[str] | None, exclude: list[str] | None = None):
        include_any = include_any or []
        exclude = exclude or []
        self.inc_patterns = [_stem_to_pattern(t) for t in include_any]
        self.exc_patterns = [_stem_to_pattern(t) for t in exclude]

    def match(self, title: str, summary: str = "") -> bool:
        text = _norm(f"{title}\n{summary}")
        for p in self.exc_patterns:
            if p.search(text):
                return False
        if not self.inc_patterns:
            return True
        return any(p.search(text) for p in self.inc_patterns)
