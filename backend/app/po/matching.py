"""Match a parsed PO's supplier and items to existing contacts and products.

Pure functions over already-loaded rows, so they are cheap to test.

Why plain `fuzz.ratio` and not `WRatio`: WRatio scores partial overlaps highly,
so "Yantian" scored 90 against "Yantian Cookware" and would have claimed the
wrong supplier. Plain ratio on normalized names keeps those apart (61) while a
one-letter typo still scores ~94.

Why SKUs are never fuzzy-matched: "DO-5QT-RED" and "DO-5QT-BLU" differ by the
part that matters, and a fuzzy score would treat them as the same product.
"""

import re
from collections.abc import Iterable
from typing import Optional

from rapidfuzz import fuzz

from app.models import Contact, Product

SUPPLIER_THRESHOLD = 88
PRODUCT_NAME_THRESHOLD = 90

# Words that name a legal form, not the company itself.
_LEGAL_SUFFIXES = {"co", "ltd", "limited", "inc", "llc", "corp", "corporation", "company", "gmbh", "plc"}


# Uppercase a SKU and drop spaces and separators, so "do-5qt red" equals "DO5QTRED".
def normalize_sku(sku: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", sku.upper())


# Lowercase a name, drop punctuation and legal-form words, collapse spaces.
def _normalize_name(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    return " ".join(w for w in words if w not in _LEGAL_SUFFIXES)


# Similarity of two names after normalization, 0-100.
def _name_score(a: str, b: str) -> float:
    return fuzz.ratio(_normalize_name(a), _normalize_name(b))


# Best contact whose company or person name is close enough to the parsed supplier name.
def match_supplier(name: Optional[str], contacts: Iterable[Contact]) -> Optional[Contact]:
    if not name:
        return None
    best, best_score = None, 0.0
    for c in contacts:
        score = max(_name_score(name, c.name), _name_score(name, c.company) if c.company else 0.0)
        if score > best_score:
            best, best_score = c, score
    return best if best_score >= SUPPLIER_THRESHOLD else None


# Product with the same normalized SKU; by name only when the PO gave no SKU.
def match_product(sku: Optional[str], name: Optional[str], products: Iterable[Product]) -> Optional[Product]:
    products = list(products)
    if sku:
        wanted = normalize_sku(sku)
        return next((p for p in products if normalize_sku(p.sku) == wanted), None)
    if not name:
        return None
    best, best_score = None, 0.0
    for p in products:
        score = _name_score(name, p.name)
        if score > best_score:
            best, best_score = p, score
    return best if best_score >= PRODUCT_NAME_THRESHOLD else None
