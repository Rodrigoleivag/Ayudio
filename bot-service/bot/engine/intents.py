"""Tiny deterministic intent helpers (no LLM needed for yes/no on a pending confirmation)."""

import re
import unicodedata


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", t).strip()


_YES = {
    "si",
    "sii",
    "siii",
    "confirmo",
    "confirmar",
    "confirmado",
    "dale",
    "ok",
    "okay",
    "okey",
    "correcto",
    "de acuerdo",
    "perfecto",
    "listo",
    "ya",
    "bueno",
    "si confirmo",
    "si por favor",
    "si porfa",
    "claro",
    "si dale",
    "ya dale",
    "afirmativo",
    "yes",
}
_NO = {"no", "nop", "nope", "no gracias", "cancela", "cancelar", "mejor no", "olvidalo", "no quiero", "no confirmo"}


def is_affirmative(text: str) -> bool:
    t = _norm(text)
    return t in _YES or (len(t.split()) <= 4 and t.split()[:1] == ["si"] and "no" not in t.split())


def is_negative(text: str) -> bool:
    return _norm(text) in _NO
