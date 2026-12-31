#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_pdf_extraction_fuzzer.py
===================================
Fuzzer impitoyable et hermétique ciblant la tête d'extraction PDF du pipeline ScrapperBF :
  1. recuperer_nouveaux_pdf_quotidien.py (extraire_numero_bulletin, _bulletin_exact_variants, telecharger_un_bulletin)
  2. segment_and_crop_avis.py            (extraire_metadonnees_pdf, traiter_bulletin_pdf, macro_splitter helpers)
  3. resultats_md_splitter.py            (parse_md_to_unit, _chunk_group_index, _slugify, _is_pdf_intact, regex numéros, split_pdf_to_md)
  4. agent_extracteur_communiques.py     (_normalize_bulletin_key, extraire_date_parution, segment_text_communiques, classify_raw_type)
  5. ingest_bulletin.py                  (parse_frontmatter, detect_type_procedure)
  6. llm_extract_bulletin.py & llm_client.py (_bulletin_digits, _bulletin_exact_variants, _to_int, _lot_int, _to_str, _parse_json_robust)

Garanties hermétiques :
  - Aucune modification de marches_publics_burkina.db
  - Aucun appel réseau / LLM / Supabase réel
  - Tous les fichiers PDF/MD temporaires sont créés dans TemporaryDirectory()
  - Seed fixe pour reproductibilité totale
  - Rapport JSON écrit dans logs/fuzzer_report.json

Exécution :
  python tests/test_pdf_extraction_fuzzer.py
"""

from __future__ import annotations

import datetime
import io
import json
import logging
import os
import random
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# Empêcher la création de spam dans logs/veille_quotidienne_*.log pendant le fuzzing
_orig_file_handler = logging.FileHandler


class _NullFileHandler(logging.NullHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__()


logging.FileHandler = _NullFileHandler  # type: ignore[misc]
try:
    import recuperer_nouveaux_pdf_quotidien as rq
finally:
    logging.FileHandler = _orig_file_handler  # type: ignore[misc]

import segment_and_crop_avis as sca
from prod_pipeline import macro_splitter as ms
import resultats_md_splitter as rms
import agent_extracteur_communiques as aec
import ingest_bulletin as ib
import llm_extract_bulletin as leb
import llm_client as lc

SEED = 20261231
REPORT_PATH = BASE_DIR / "logs" / "fuzzer_report.json"
REDOS_THRESHOLD_SEC = 0.50


# ---------------------------------------------------------------------------
# Helpers de génération fuzz et de PDF synthétiques minimaux
# ---------------------------------------------------------------------------

def _make_minimal_pdf_bytes(pages_text: List[str]) -> bytes:
    """Construit un PDF 1.4 valide minimal sans dépendance externe."""
    objects: List[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder
    pages_id = add_obj(b"")    # placeholder
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: List[int] = []
    for txt in pages_text:
        safe = (
            txt.replace("\\", "\\\\")
               .replace("(", "\\(")
               .replace(")", "\\)")
               .encode("latin-1", errors="replace")
        )
        lines = safe.split(b"\n")
        stream_parts = [b"BT /F1 10 Tf 40 760 Td 12 TL"]
        for i, ln in enumerate(lines):
            if i > 0:
                stream_parts.append(b"T*")
            stream_parts.append(b"(" + ln + b") Tj")
        stream_parts.append(b"ET")
        stream = b"\n".join(stream_parts)
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        page_id = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _rand_str(rng: random.Random, min_len: int = 0, max_len: int = 80, alphabet: Optional[str] = None) -> str:
    if alphabet is None:
        alphabet = (
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
            " -_()[]{}.,:;/\\°'\"\n\t\r"
            "éèêëàâùûôîïçÉÈÀ"
            "\x00\x01\x07\x0b\x0c\x1b\x7f"
            "\u200b\u2013\u2014\ufeff\xa0"
            "📄⚠️🔥"
            "４５６"
        )
    n = rng.randint(min_len, max_len)
    return "".join(rng.choice(alphabet) for _ in range(n))


def _mutate_string(rng: random.Random, base: str) -> str:
    s = base
    ops = rng.randint(1, 3)
    for _ in range(ops):
        op = rng.choice(["insert_null", "insert_ws", "insert_uni", "dup", "case", "punct", "trunc", "emoji"])
        pos = rng.randint(0, len(s)) if s else 0
        if op == "insert_null":
            s = s[:pos] + "\x00" + s[pos:]
        elif op == "insert_ws":
            s = s[:pos] + rng.choice([" ", "\t", "\n", "\r\n", "\xa0", "   "]) + s[pos:]
        elif op == "insert_uni":
            s = s[:pos] + rng.choice(["\u200b", "\u2013", "\u2014", "\ufeff", "é", "e\u0301", "\ud800"]) + s[pos:]
        elif op == "dup" and len(s) < 500:
            s = s + rng.choice([" ", "_", "-"]) + s
        elif op == "case":
            s = s.upper() if rng.random() < 0.5 else s.lower()
        elif op == "punct":
            s = s[:pos] + rng.choice(["(", ")", "[", "]", "{", "}", ":", "'", '"', "/", "\\", ",", "."]) + s[pos:]
        elif op == "trunc" and len(s) > 2:
            s = s[:rng.randint(1, len(s) - 1)]
        elif op == "emoji":
            s = s[:pos] + rng.choice(["📄", "🔥", "🚨", "😀"]) + s[pos:]
    return s


def _safe_repr(val: Any, limit: int = 160) -> str:
    try:
        r = repr(val)
    except Exception as exc:  # noqa: BLE001
        r = f"<unreprable {type(val).__name__}: {exc}>"
    return r if len(r) <= limit else r[:limit] + f"...(len={len(r)})"


# ---------------------------------------------------------------------------
# Collecteur de résultats du fuzzer
# ---------------------------------------------------------------------------

class FuzzRunner:
    def __init__(self, seed: int = SEED) -> None:
        self.seed = seed
        self.rng = random.Random(seed)
        self.total_cases = 0
        self.passed = 0
        self.failures: List[Dict[str, Any]] = []
        self.crashes: List[Dict[str, Any]] = []
        self.by_module: Dict[str, Dict[str, int]] = {}

    def _bump_mod(self, module: str, ok: bool, is_crash: bool = False) -> None:
        st = self.by_module.setdefault(module, {"total": 0, "passed": 0, "failures": 0, "crashes": 0})
        st["total"] += 1
        if ok:
            st["passed"] += 1
        else:
            st["failures"] += 1
            if is_crash:
                st["crashes"] += 1

    def record_failure(
        self,
        *,
        case_id: str,
        module: str,
        function: str,
        input_val: Any,
        category: str,
        severity: str,
        detail: str,
        actual: Any = None,
        expected: str = "",
        is_crash: bool = False,
    ) -> None:
        entry = {
            "case_id": case_id,
            "module": module,
            "function": function,
            "input": _safe_repr(input_val),
            "category": category,
            "severity": severity,
            "detail": detail,
            "actual": _safe_repr(actual) if actual is not None else None,
            "expected": expected,
        }
        self.failures.append(entry)
        if is_crash:
            self.crashes.append(entry)
        self._bump_mod(module, ok=False, is_crash=is_crash)

    def run_case(
        self,
        *,
        case_id: str,
        module: str,
        function: str,
        input_val: Any,
        fn: Callable[[], Any],
        check: Optional[Callable[[Any], Optional[Tuple[str, str, str]]]] = None,
        crash_severity: str = "HIGH",
        allow_exceptions: Tuple[type, ...] = (),
        max_sec: float = REDOS_THRESHOLD_SEC,
    ) -> Any:
        """Exécute un cas de fuzzing et enregistre crash / ReDoS / mauvaise sortie."""
        self.total_cases += 1
        t0 = time.perf_counter()
        try:
            res = fn()
        except allow_exceptions as exc:
            dt = time.perf_counter() - t0
            if dt > max_sec:
                self.record_failure(
                    case_id=case_id,
                    module=module,
                    function=function,
                    input_val=input_val,
                    category="redos",
                    severity="HIGH",
                    detail=f"Exécution lente ({dt:.3f}s > {max_sec}s) avant exception {type(exc).__name__}",
                    expected=f"< {max_sec}s",
                )
                return None
            self.passed += 1
            self._bump_mod(module, ok=True)
            return None
        except Exception as exc:  # noqa: BLE001
            self.record_failure(
                case_id=case_id,
                module=module,
                function=function,
                input_val=input_val,
                category="crash",
                severity=crash_severity,
                detail=f"{type(exc).__name__}: {exc}",
                expected="Gestion propre sans exception non gérée",
                is_crash=True,
            )
            return None

        dt = time.perf_counter() - t0
        if dt > max_sec:
            self.record_failure(
                case_id=case_id,
                module=module,
                function=function,
                input_val=input_val,
                category="redos",
                severity="HIGH",
                detail=f"Exécution lente ({dt:.3f}s > {max_sec}s) — risque ReDoS/O(n²)",
                actual=res,
                expected=f"< {max_sec}s",
            )
            return res

        if check is not None:
            verdict = check(res)
            if verdict is not None:
                category, severity, detail = verdict
                self.record_failure(
                    case_id=case_id,
                    module=module,
                    function=function,
                    input_val=input_val,
                    category=category,
                    severity=severity,
                    detail=detail,
                    actual=res,
                )
                return res

        self.passed += 1
        self._bump_mod(module, ok=True)
        return res


# ---------------------------------------------------------------------------
# Fake HTTP response pour telecharger_un_bulletin
# ---------------------------------------------------------------------------

class _FakeHTTPResponse:
    def __init__(self, payload: bytes, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


# ---------------------------------------------------------------------------
# Suites de fuzzing
# ---------------------------------------------------------------------------

def fuzz_recuperer_nouveaux_pdf(fr: FuzzRunner, tmp_dir: Path) -> None:
    mod = "recuperer_nouveaux_pdf_quotidien"

    # 1A. Cas adversariaux ciblés sur extraire_numero_bulletin()
    targeted: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("double_hyphen", "Quotidien N° 4565-4566", lambda r: ("truncation", "HIGH", "Perd le second numéro -4566 du bulletin double") if r == "4565" else None),
        ("double_hyphen_compact", "Quotidien n°4565-4566.pdf", lambda r: ("truncation", "HIGH", "Perd le second numéro -4566 du bulletin double") if r == "4565" else None),
        ("double_underscore", "Quotidien N°4565_4566", lambda r: ("truncation", "HIGH", "Perd le second numéro _4566 du bulletin double") if r == "4565" else None),
        ("bis_parens", "Quotidien N° 4552 (bis)", lambda r: ("bad_output", "MEDIUM", f"Attendu '4552_bis', obtenu {r!r}") if r != "4552_bis" else None),
        ("bis_underscore", "Quotidien N° 4552_bis", lambda r: ("truncation", "HIGH", "Perd le suffixe '_bis' (underscore non reconnu par regex)") if r != "4552_bis" else None),
        ("bis_no_space", "Quotidien N°4552bis", lambda r: ("truncation", "MEDIUM", "Perd le suffixe 'bis' accolé") if r != "4552_bis" else None),
        ("ter_space", "Quotidien N° 4552 ter", lambda r: ("bad_output", "MEDIUM", f"Attendu '4552_ter', obtenu {r!r}") if r != "4552_ter" else None),
        ("quater_parens", "Quotidien N° 4552 (quater)", lambda r: ("bad_output", "MEDIUM", f"Attendu '4552_quater', obtenu {r!r}") if r != "4552_quater" else None),
        ("zero_num", "Quotidien N° 0000", lambda r: ("bad_output", "LOW", "Accepte le numéro sentinelle invalide '0000'") if r == "0000" else None),
        ("five_digits", "Quotidien N° 45521", lambda r: ("truncation", "MEDIUM", "Tronque silencieusement un numéro à 5 chiffres (45521 -> 4552)") if r == "4552" else None),
        ("fp_year_in_titre", "Quotidien du 15 juin 2026 n° 4550", lambda r: ("false_positive", "HIGH", "Capture l'année '2026' (match 'n 2026') au lieu de '4550' !") if r == "2026" else None),
        ("fp_year_edition", "Édition 2026 — Quotidien N° 4550", lambda r: ("false_positive", "HIGH", "Capture l'année '2026' (match 'n 2026') au lieu de '4550' !") if r == "2026" else None),
        ("fp_no_numero_just_year", "Rapport annuel édition 2026", lambda r: ("false_positive", "HIGH", "Extrait l'année '2026' comme numéro de bulletin") if r == "2026" else None),
        ("fp_en_year", "Publié en 2027 sans numéro", lambda r: ("false_positive", "HIGH", "Extrait '2027' via 'n 2027' comme numéro de bulletin") if r == "2027" else None),
        ("fp_street_num", "Avenue de la nation 1234", lambda r: ("false_positive", "MEDIUM", "Faux positif sur 'n 1234'") if r == "1234" else None),
        ("unclosed_paren", "Quotidien N° 4552 (bis", lambda r: ("bad_output", "LOW", f"Parenthèse non fermée -> {r!r}") if r != "4552_bis" else None),
        ("fullwidth_digits", "Quotidien N° ４５５２", lambda r: ("bad_output", "MEDIUM", f"Chiffres pleine largeur non normalisés en ASCII -> {r!r}") if r == "４５５２" else None),
        ("arabic_digits", "Quotidien N° ٤٥٥٢", lambda r: ("bad_output", "MEDIUM", f"Chiffres arabes-indiens non normalisés en ASCII -> {r!r}") if r == "٤٥٥٢" else None),
        ("zwsp_between", "Quotidien N°\u200b4552", lambda r: None),
        ("null_byte_in_suffix", "Quotidien N° 4552\x00bis", lambda r: ("bad_output", "LOW", "Null byte interrompt le suffixe bis") if r == "4552" else None),
        ("empty", "", lambda r: ("bad_output", "MEDIUM", "Devrait retourner None") if r is not None else None),
        ("whitespace_only", "   \t\n  ", lambda r: ("bad_output", "MEDIUM", "Devrait retourner None") if r is not None else None),
        ("emoji_only", "📄🔥🚀", lambda r: ("bad_output", "MEDIUM", "Devrait retourner None") if r is not None else None),
        ("control_chars", "\x00\x01\x02\x07\x1b", lambda r: ("bad_output", "MEDIUM", "Devrait retourner None") if r is not None else None),
        ("huge_10k_valid", "A" * 5000 + " Quotidien N° 4555 " + "B" * 5000, lambda r: ("bad_output", "MEDIUM", f"Attendu '4555', obtenu {r!r}") if r != "4555" else None),
        ("huge_10k_spaces_redos", "N" + " " * 10000 + "!", None),
        ("huge_10k_no_redos", "n" + "o° " * 3500 + "x", None),
        ("huge_10k_digits", "N° " + "9" * 10000, None),
        ("none_input", None, lambda r: None),
        ("non_str_int", 4552, None),
        ("non_str_list", ["Quotidien N° 4552"], None),
        ("non_str_dict", {"titre": "Quotidien N° 4552"}, None),
        ("non_str_bytes", b"Quotidien N\xb0 4552", None),
        ("bis_and_ter", "Quotidien N° 4552 bis ter", None),
        ("surrogate", "Quotidien N° 4552 \ud800", None),
        ("part2_suffix", "Quotidien N° 4552 part2", None),
        ("two_digits", "Quotidien N° 12", None),
    ]
    for cid, inp, chk in targeted:
        fr.run_case(
            case_id=f"rq_num_{cid}",
            module=mod,
            function="extraire_numero_bulletin",
            input_val=inp,
            fn=lambda x=inp: rq.extraire_numero_bulletin(x),
            check=chk,
            crash_severity="MEDIUM" if cid.startswith("non_str") else "HIGH",
        )

    # 1B. 40 mutations fuzzées aléatoires sur extraire_numero_bulletin
    seeds = ["Quotidien N° 4565-4566", "Quotidien N°4552 (bis)", "Quotidien N°4552_bis", "Quotidien n° 4552 ter", "Bulletin 0000"]
    for i in range(40):
        s = _mutate_string(fr.rng, fr.rng.choice(seeds)) if i < 25 else _rand_str(fr.rng, 0, 120)
        fr.run_case(
            case_id=f"rq_num_fuzz_{i:02d}",
            module=mod,
            function="extraire_numero_bulletin",
            input_val=s,
            fn=lambda x=s: rq.extraire_numero_bulletin(x),
            check=lambda r: ("bad_output", "MEDIUM", f"Caractère de contrôle/null dans la sortie : {r!r}")
            if isinstance(r, str) and any(ord(c) < 32 for c in r) else None,
        )

    # 1C. _bulletin_exact_variants (doublon dans recuperer_nouveaux_pdf_quotidien.py)
    for cid, inp, chk in [
        ("none", None, lambda r: ("bad_output", "MEDIUM", f"Génère des variantes pour chaîne vide : {r!r}") if "" in r else None),
        ("empty", "", lambda r: ("bad_output", "HIGH", f"Contient '' et 'Quotidien N°' qui matchent des lignes vides en SQL : {r!r}") if "" in r else None),
        ("hyphen", "4565-4566", lambda r: ("bad_output", "HIGH", f"Supprime le tiret et transforme 4565-4566 en 45654566 : {r!r}") if "45654566" in r else None),
        ("bis", "4552_bis", None),
        ("surrogate", "4552\ud800", None),
        ("huge", "4" * 10000, None),
    ]:
        fr.run_case(
            case_id=f"rq_bvar_{cid}",
            module=mod,
            function="_bulletin_exact_variants",
            input_val=inp,
            fn=lambda x=inp: rq._bulletin_exact_variants(x),
            check=chk,
        )

    # 1D. telecharger_un_bulletin() — hermétique (mock urlopen, sleep, _r2, DOWNLOAD_DIR/CLASSES_DIR)
    dl_dir = tmp_dir / "dl"
    cls_dir = tmp_dir / "cls"
    dl_dir.mkdir(parents=True, exist_ok=True)
    cls_dir.mkdir(parents=True, exist_ok=True)

    valid_pdf_body = _make_minimal_pdf_bytes(["Quotidien N 4599 - Lundi 04 janvier 2027"])
    # Remplir pour passer le seuil > 10000 octets
    padded_valid_pdf = valid_pdf_body + b"\n%" + b"A" * 11000 + b"\n%%EOF\n"
    corrupt_pdf_10k = b"%PDF-" + b"\x00" * 12000  # header OK, pas de %%EOF, corrompu !
    html_12k = b"<html><body>502 Bad Gateway " + b"X" * 12000 + b"</body></html>"
    rand_bin_12k = fr.rng.randbytes(12000)
    truncated_pdf = b"%PDF-"
    empty_bytes = b""

    dl_cases: List[Tuple[str, Any, bytes, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("item_none", None, empty_bytes, None),
        ("item_list", [], empty_bytes, None),
        ("titre_none", {"id": 1, "titre": None, "datePublication": "2026-12-01", "pdfs": [{"rang": 1, "nom": "Quotidien N°4590.pdf"}]}, empty_bytes, None),
        ("titre_int", {"id": 1, "titre": 4590, "datePublication": "2026-12-01", "pdfs": [{"rang": 1}]}, empty_bytes, None),
        ("pdfs_missing", {"id": 1, "titre": "Quotidien N°4590", "datePublication": "2026-12-01"}, empty_bytes, None),
        ("pdfs_none", {"id": 1, "titre": "Quotidien N°4590", "datePublication": "2026-12-01", "pdfs": None}, empty_bytes, None),
        ("pdfs_int", {"id": 1, "titre": "Quotidien N°4590", "pdfs": 123}, empty_bytes, None),
        ("pdfs_str", {"id": 1, "titre": "Quotidien N°4590", "pdfs": "abc"}, empty_bytes, None),
        ("pdfs_dict", {"id": 1, "titre": "Quotidien N°4590", "pdfs": {"rang": 1}}, empty_bytes, None),
        ("pdf_info_none", {"id": 1, "titre": "Quotidien N°4590", "pdfs": [None]}, empty_bytes, None),
        ("pdf_info_str", {"id": 1, "titre": "Quotidien N°4590", "pdfs": ["bad"]}, empty_bytes, None),
        ("rang_str", {"id": 1, "titre": "Quotidien N°4591", "pdfs": [{"rang": "2", "nom": ""}]}, padded_valid_pdf, None),
        ("rang_none", {"id": 1, "titre": "Quotidien N°4591", "pdfs": [{"rang": None, "nom": ""}]}, padded_valid_pdf, None),
        ("rang_negative", {"id": 1, "titre": "Quotidien N°4592", "pdfs": [{"rang": -1, "nom": ""}]}, padded_valid_pdf,
         lambda r: ("bad_output", "MEDIUM", "Accepte un rang négatif (-1) et télécharge .../pdfs/-1") if r else None),
        ("rang_zero", {"id": 1, "titre": "Quotidien N°4593", "pdfs": [{"rang": 0, "nom": ""}]}, padded_valid_pdf,
         lambda r: ("bad_output", "MEDIUM", "Accepte un rang 0 et télécharge .../pdfs/0") if r else None),
        ("rang_float_nan", {"id": 1, "titre": "Quotidien N°4594", "pdfs": [{"rang": float("nan"), "nom": ""}]}, padded_valid_pdf,
         lambda r: ("bad_output", "MEDIUM", "Accepte rang=NaN dans l'URL SECOP") if r else None),
        ("rang_bool_true", {"id": 1, "titre": "Quotidien N°4595", "pdfs": [{"rang": True, "nom": ""}]}, padded_valid_pdf, None),
        ("nom_int", {"id": 1, "titre": "Quotidien N°4596", "pdfs": [{"rang": 1, "nom": 42}]}, padded_valid_pdf, None),
        ("nom_list", {"id": 1, "titre": "Quotidien N°4596", "pdfs": [{"rang": 1, "nom": ["x"]}]}, padded_valid_pdf, None),
        ("date_invalid_str", {"id": 1, "titre": "Quotidien N°4601", "datePublication": "2027-02-30T99:99", "pdfs": [{"rang": 1}]}, padded_valid_pdf, None),
        ("date_int", {"id": 1, "titre": "Quotidien N°4602", "datePublication": 20270101, "pdfs": [{"rang": 1}]}, padded_valid_pdf, None),
        ("date_list", {"id": 1, "titre": "Quotidien N°4603", "datePublication": ["2027-01-01"], "pdfs": [{"rang": 1}]}, padded_valid_pdf, None),
        ("id_traversal", {"id": "../../admin", "titre": "Quotidien N°4604", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, padded_valid_pdf,
         lambda r: ("bad_output", "HIGH", "Injecte pub_id non validé ('../../admin') directement dans l'URL SECOP") if r else None),
        ("pdf_truncated_5b", {"id": 1, "titre": "Quotidien N°4610", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, truncated_pdf,
         lambda r: ("bad_output", "HIGH", "A accepté un PDF tronqué de 5 octets") if r else None),
        ("pdf_empty_0b", {"id": 1, "titre": "Quotidien N°4611", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, empty_bytes,
         lambda r: ("bad_output", "HIGH", "A accepté un fichier vide 0 octet") if r else None),
        ("pdf_html_12k", {"id": 1, "titre": "Quotidien N°4612", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, html_12k,
         lambda r: ("bad_output", "HIGH", "A accepté du HTML au lieu d'un PDF") if r else None),
        ("pdf_random_bin_12k", {"id": 1, "titre": "Quotidien N°4613", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, rand_bin_12k,
         lambda r: ("bad_output", "HIGH", "A accepté du binaire aléatoire") if r else None),
        ("pdf_corrupt_no_eof_12k", {"id": 1, "titre": "Quotidien N°4614", "datePublication": "2027-01-01", "pdfs": [{"rang": 1}]}, corrupt_pdf_10k,
         lambda r: ("bad_output", "HIGH", "Accepte un PDF corrompu (%PDF- + 12Ko de zéros, sans %%EOF) !") if r else None),
        ("pdf_valid_part2", {"id": 1, "titre": "Quotidien N°4615", "datePublication": "2027-01-01", "pdfs": [{"rang": 2, "nom": ""}]}, padded_valid_pdf,
         lambda r: ("bad_output", "MEDIUM", f"Attendu 4615_part2, obtenu {r!r}") if not (r and r[0][0] == "4615_part2") else None),
    ]

    with (
        patch.object(rq, "DOWNLOAD_DIR", dl_dir),
        patch.object(rq, "CLASSES_DIR", cls_dir),
        patch.object(rq, "_r2", return_value=None),
        patch.object(rq.time, "sleep", return_value=None),
        patch.object(rq.logger, "disabled", True),
    ):
        for cid, item, body, chk in dl_cases:
            # Nettoyer le dossier dl pour éviter les dédups inter-cas
            for p in dl_dir.glob("*"):
                p.unlink(missing_ok=True)
            with patch.object(rq.urllib.request, "urlopen", side_effect=lambda *a, _b=body, **kw: _FakeHTTPResponse(_b)):
                fr.run_case(
                    case_id=f"rq_dl_{cid}",
                    module=mod,
                    function="telecharger_un_bulletin",
                    input_val=item,
                    fn=lambda it=item: rq.telecharger_un_bulletin(it),
                    check=chk,
                    crash_severity="HIGH",
                )

        # 15 mutations aléatoires d'items SECOP
        for i in range(15):
            item_fuzz: Any = {
                "id": fr.rng.choice([None, -5, "abc", 12345, "../x"]),
                "titre": fr.rng.choice([None, "", 123, _rand_str(fr.rng, 0, 50), "Quotidien N°4620"]),
                "datePublication": fr.rng.choice([None, "", "2027-13-45", 999, "bad-date"]),
                "pdfs": fr.rng.choice([
                    None,
                    [],
                    [{"rang": fr.rng.choice([None, -1, 0, 1, 2, "abc"]), "nom": fr.rng.choice([None, "", 99, _rand_str(fr.rng, 0, 30)])}],
                ]),
            }
            for p in dl_dir.glob("*"):
                p.unlink(missing_ok=True)
            body = fr.rng.choice([empty_bytes, truncated_pdf, html_12k, corrupt_pdf_10k])
            with patch.object(rq.urllib.request, "urlopen", side_effect=lambda *a, _b=body, **kw: _FakeHTTPResponse(_b)):
                fr.run_case(
                    case_id=f"rq_dl_fuzz_{i:02d}",
                    module=mod,
                    function="telecharger_un_bulletin",
                    input_val=item_fuzz,
                    fn=lambda it=item_fuzz: rq.telecharger_un_bulletin(it),
                    crash_severity="HIGH",
                )


def fuzz_segment_and_crop_avis(fr: FuzzRunner, tmp_dir: Path) -> None:
    mod = "segment_and_crop_avis"
    p_dir = tmp_dir / "pdfs"
    p_dir.mkdir(parents=True, exist_ok=True)

    # Créer des PDFs synthétiques variés
    f_empty = p_dir / "Quotidien N°4700.pdf"
    f_empty.write_bytes(b"")

    f_corrupt = p_dir / "Quotidien N°4701.pdf"
    f_corrupt.write_bytes(b"%PDF-1.4\n%%CORRUPTEDGARBAGE\x00\x01")

    f_rand = p_dir / "Quotidien N°4702.pdf"
    f_rand.write_bytes(fr.rng.randbytes(4096))

    f_html = p_dir / "Quotidien N°4703.pdf"
    f_html.write_bytes(b"<html><body>Not a PDF</body></html>")

    f_2027_only_date = p_dir / "Quotidien N°4704.pdf"
    f_2027_only_date.write_bytes(_make_minimal_pdf_bytes([
        "MINISTERE DES FINANCES\nLundi 11 janvier 2027\nQuotidien des marches publics",
        "Texte sans sommaire ni numero de page",
    ]))

    f_2027_header = p_dir / "Quotidien N°4705.pdf"
    f_2027_header.write_bytes(_make_minimal_pdf_bytes([
        "N° 4705 - Mardi 12 janvier 2027\nN° 3827 - lundi 04 Mars 2024",
        "SOMMAIRE\nRESULTATS\nMinisteres... P. 3\nAVIS\nFournitures... P. 5",
    ]))

    f_double_num = p_dir / "Quotidien N°4565-4566.pdf"
    f_double_num.write_bytes(_make_minimal_pdf_bytes([
        "N° 4565-4566 - Mercredi 13 janvier 2027",
        "SOMMAIRE vide",
    ]))

    f_bis_num = p_dir / "Quotidien N°4552 (bis).pdf"
    f_bis_num.write_bytes(_make_minimal_pdf_bytes([
        "Couverture sans date ni tiret",
        "SOMMAIRE vide",
    ]))

    f_year_prefix = p_dir / "2026_Quotidien_4550.pdf"
    f_year_prefix.write_bytes(_make_minimal_pdf_bytes([
        "Couverture vide",
        "Pas de sommaire",
    ]))

    f_1page_only = p_dir / "Quotidien N°4706.pdf"
    f_1page_only.write_bytes(_make_minimal_pdf_bytes([
        "N° 4706 - Jeudi 14 janvier 2027"
    ]))

    f_ctrl_text = p_dir / "Quotidien N°4707.pdf"
    f_ctrl_text.write_bytes(_make_minimal_pdf_bytes([
        "N° 4707 - \x00\x01Vendredi 15 janvier 2027\x07",
        "SOMMAIRE\nB. P. 240 Ouagadougou\nC.P. 15\nP. 0",
    ]))

    f_template_2099 = p_dir / "Quotidien N°4708.pdf"
    f_template_2099.write_bytes(_make_minimal_pdf_bytes([
        "N° 3827 - lundi 04 Mars 2024\nN° 9999 - vendredi 31 decembre 2099",
        "SOMMAIRE\nAvis... P. 3",
    ]))

    meta_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("empty_0b", str(f_empty), None),
        ("corrupt_pdf", str(f_corrupt), None),
        ("random_bin", str(f_rand), None),
        ("html_file", str(f_html), None),
        ("date_2027_isolated", str(f_2027_only_date),
         lambda r: ("bad_output", "HIGH", f"Regex Priorité 3 code '2026' en dur -> date 2027 perdue : {r!r}") if r[1] == "Date inconnue" else None),
        ("date_2027_header", str(f_2027_header), None),
        ("double_num_4565_4566", str(f_double_num),
         lambda r: ("truncation", "HIGH", f"Perd '-4566' dans le numéro de bulletin : {r!r}") if "4566" not in str(r[0]) else None),
        ("bis_num_fallback", str(f_bis_num),
         lambda r: ("truncation", "MEDIUM", f"Perd '(bis)' dans le numéro de bulletin : {r!r}") if "bis" not in str(r[0]).lower() else None),
        ("year_prefix_filename", str(f_year_prefix),
         lambda r: ("false_positive", "HIGH", f"Capture l'année '2026' du nom de fichier au lieu du numéro '4550' : {r!r}") if "2026" in str(r[0]) else None),
        ("one_page_only", str(f_1page_only), None),
        ("ctrl_chars", str(f_ctrl_text), None),
        ("template_fake_9999", str(f_template_2099), None),
        ("nonexistent_path", str(p_dir / "nope.pdf"), None),
        ("none_path", None, None),
    ]
    for cid, pth, chk in meta_cases:
        fr.run_case(
            case_id=f"sca_meta_{cid}",
            module=mod,
            function="extraire_metadonnees_pdf",
            input_val=pth,
            fn=lambda x=pth: sca.extraire_metadonnees_pdf(x),
            check=chk,
        )

    # traiter_bulletin_pdf sur PDF vide / corrompu / binaire aléatoire (avec stdout silencieux)
    out_dir = tmp_dir / "avis_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    for cid, pth in [
        ("empty_0b", str(f_empty)),
        ("corrupt_pdf", str(f_corrupt)),
        ("random_bin", str(f_rand)),
        ("html_file", str(f_html)),
        ("no_sommaire_2027", str(f_2027_only_date)),
        ("one_page_only", str(f_1page_only)),
    ]:
        with patch("sys.stdout", new_callable=io.StringIO):
            fr.run_case(
                case_id=f"sca_traiter_{cid}",
                module=mod,
                function="traiter_bulletin_pdf",
                input_val=Path(pth).name,
                fn=lambda x=pth: sca.traiter_bulletin_pdf(x, base_output_dir=str(out_dir)),
                crash_severity="HIGH",
            )

    # Helpers macro_splitter directement
    for cid, secs, total_p, chk in [
        ("total_0", [{"context": "Avis", "page_printed_start": 3}], 0, None),
        ("neg_start", [{"context": "Avis", "page_printed_start": -5, "page_printed_end": -2}], 10, None),
        ("inverted_range", [{"context": "Avis", "page_printed_start": 8, "page_printed_end": 3}], 10, None),
        ("str_page_start", [{"context": "Avis", "page_printed_start": "3"}], 10, None),
        ("page_0", [{"context": "Avis", "page_printed_start": 0}], 10, None),
        ("missing_key", [{"context": "Avis"}], 10, None),
        ("empty_list", [], 10, None),
        ("huge_page", [{"context": "Avis", "page_printed_start": 10**9}], 5, None),
    ]:
        fr.run_case(
            case_id=f"ms_calib_{cid}",
            module="prod_pipeline.macro_splitter",
            function="calibrate_and_bound_sections",
            input_val={"sections": secs, "total_pages": total_p},
            fn=lambda s=secs, tp=total_p: ms.calibrate_and_bound_sections(s, tp),
            check=chk,
        )

    for cid, pth, chk in [
        ("sommaire_bp_space", str(f_ctrl_text),
         lambda r: ("false_positive", "MEDIUM", f"B. P. 240 / C.P. 15 parsés comme pages de sommaire : {r!r}") if any(s.get("page_printed_start") in (240, 15) for s in r) else None),
        ("sommaire_1page", str(f_1page_only), None),
        ("sommaire_corrupt", str(f_corrupt), None),
    ]:
        fr.run_case(
            case_id=f"ms_sommaire_{cid}",
            module="prod_pipeline.macro_splitter",
            function="parse_sommaire_page2",
            input_val=Path(pth).name,
            fn=lambda x=pth: ms.parse_sommaire_page2(x, "Quotidien N°4707"),
            check=chk,
        )

    # 12 fichiers fuzz PDF texte aléatoire
    for i in range(12):
        txt = _rand_str(fr.rng, 0, 200, "abcdefghijklmnopqrstuvwxyz0123456789 .-/()N°\nPà")
        fp = p_dir / f"fuzz_{i:02d}.pdf"
        fp.write_bytes(_make_minimal_pdf_bytes([txt, txt]))
        fr.run_case(
            case_id=f"sca_meta_fuzz_{i:02d}",
            module=mod,
            function="extraire_metadonnees_pdf",
            input_val=fp.name,
            fn=lambda x=str(fp): sca.extraire_metadonnees_pdf(x),
        )
        fr.run_case(
            case_id=f"ms_sommaire_fuzz_{i:02d}",
            module="prod_pipeline.macro_splitter",
            function="parse_sommaire_page2",
            input_val=fp.name,
            fn=lambda x=str(fp): ms.parse_sommaire_page2(x, f"fuzz_{i}"),
        )


def fuzz_resultats_md_splitter(fr: FuzzRunner, tmp_dir: Path) -> None:
    mod = "resultats_md_splitter"
    md_dir = tmp_dir / "md_res"
    md_dir.mkdir(parents=True, exist_ok=True)

    # 3A. Regex numéro de bulletin (exactement celle de resultats_md_splitter.py l.214)
    res_num_re = re.compile(
        r"(?:Quotidien\s*N?[°o]?\s*|N)(\d{3,4}(?:[_\s]*\(?(?:bis|ter|quater|part\d+)\)?|[-_]\d{4})?)",
        re.I,
    )
    stem_cases: List[Tuple[str, str, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("4552_bis", "Quotidien N°4552_bis", lambda m: ("bad_output", "HIGH", f"Attendu 4552_bis, obtenu {m.group(1) if m else None!r}") if not (m and m.group(1) == "4552_bis") else None),
        ("4565-4566", "Quotidien N°4565-4566", lambda m: ("bad_output", "HIGH", f"Attendu 4565-4566, obtenu {m.group(1) if m else None!r}") if not (m and m.group(1) == "4565-4566") else None),
        ("4565_4566", "Quotidien N°4565_4566", lambda m: ("bad_output", "HIGH", f"Attendu 4565_4566, obtenu {m.group(1) if m else None!r}") if not (m and m.group(1) == "4565_4566") else None),
        ("4552_part2", "Quotidien N°4552_part2", lambda m: ("bad_output", "HIGH", f"Attendu 4552_part2, obtenu {m.group(1) if m else None!r}") if not (m and m.group(1) == "4552_part2") else None),
        ("4552_bis_part2", "Quotidien N°4552_bis_part2", lambda m: ("truncation", "HIGH", f"Perd '_part2' sur bulletin bis multi-parties : {m.group(1) if m else None!r}") if not (m and "part2" in m.group(1)) else None),
        ("4565-4566_part2", "Quotidien N°4565-4566_part2", lambda m: ("truncation", "HIGH", f"Perd '_part2' sur bulletin double multi-parties : {m.group(1) if m else None!r}") if not (m and "part2" in m.group(1)) else None),
        ("4552_parens_bis_part2", "Quotidien N°4552 (bis) part2", lambda m: ("truncation", "HIGH", f"Perd 'part2' : {m.group(1) if m else None!r}") if not (m and "part2" in m.group(1)) else None),
        ("underscore_quotidien_N", "Quotidien_N°4552_bis", lambda m: ("false_negative", "HIGH", "Échoue totalement sur 'Quotidien_N°4552_bis' (underscore après Quotidien + ° après N) !") if m is None else None),
        ("5digits", "Quotidien N°45521", lambda m: ("truncation", "MEDIUM", f"Tronque 45521 en {m.group(1)!r}") if (m and m.group(1) == "4552") else None),
        ("bulletin_no_prefix", "Bulletin_4552_2026", lambda m: ("false_negative", "MEDIUM", "Ne matche pas 'Bulletin_4552_2026'") if m is None else None),
        ("4552_ter", "Quotidien N°4552 ter", None),
        ("redos_10k", "Quotidien" + " " * 10000 + "N" + "4" * 50, None),
    ]
    for cid, stem, chk in stem_cases:
        fr.run_case(
            case_id=f"rms_num_re_{cid}",
            module=mod,
            function="split_pdf_to_md[m_num regex]",
            input_val=stem,
            fn=lambda s=stem: res_num_re.search(s),
            check=chk,
        )

    # 3B. Bug raw string dans split_folders_to_md ligne 409 (r'\\s+' au lieu de r'\s+')
    sample_b = "Quotidien N 4552 (bis)"
    m_sf = re.search(r"(\d{3,4}(?:\s*\(?bis\)?)?)", sample_b, re.I)
    if m_sf:
        fr.run_case(
            case_id="rms_split_folders_raw_escape_bug",
            module=mod,
            function="split_folders_to_md[deja_en_base regex]",
            input_val=sample_b,
            fn=lambda: f"N{re.sub(r'\\s+', '', m_sf.group(1))}".upper(),
            check=lambda r: ("bad_output", "HIGH", f"Bug r'\\\\s+' dans f-string : espaces non supprimés -> {r!r} au lieu de 'N4552(BIS)'") if " " in r else None,
        )

    # 3C. parse_md_to_unit sur frontmatter cassé, octets nuls, texte vide/énorme, invalid UTF-8
    md_cases: List[Tuple[str, bytes, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("empty", b"", None),
        ("invalid_utf8", b"\xff\xfe\x00\x00---\nbulletin_nom: bad\n---\n", None),
        ("null_bytes_fm", b"---\nemetteur: \"MIN\x00FIN\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nhello\x00world\n<!-- FIN_TEXTE_APLATI -->\n",
         lambda r: ("bad_output", "MEDIUM", f"Octets nuls conservés dans emetteur/flat_text : {r['emetteur']!r}") if "\x00" in r["flat_text"] or "\x00" in r["emetteur"] else None),
        ("broken_yaml_bool", b"---\nis_continuation: false\n_is_lot_split: false\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\ntexte\n<!-- FIN_TEXTE_APLATI -->\n", None),
        ("broken_yaml_unquoted_false", b"---\nis_continuation: False\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\ntexte\n<!-- FIN_TEXTE_APLATI -->\n",
         lambda r: ("bad_output", "HIGH", "YAML 'False' non-JSON converti en bool('False') == True !") if r["is_continuation"] is True else None),
        ("broken_yaml_list", b"---\nlots_inclus: [1, 2, 3]\nlots_labels: [a, b]\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nx\n<!-- FIN_TEXTE_APLATI -->\n", None),
        ("broken_yaml_unclosed_quote", b"---\nemetteur: \"MINISTERE\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nx\n<!-- FIN_TEXTE_APLATI -->\n", None),
        ("broken_yaml_no_colon", b"---\njust garbage line\n: empty_key\n---\nbody\n", None),
        ("broken_yaml_unclosed_fm", b"---\nemetteur: \"ABC\"\nno closing fence\n", None),
        ("bom_prefix", "\ufeff---\nemetteur: \"BOM_TEST\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nhello\n<!-- FIN_TEXTE_APLATI -->\n".encode("utf-8"),
         lambda r: ("bad_output", "HIGH", f"BOM UTF-8 casse le parsing du frontmatter -> emetteur={r['emetteur']!r}") if r["emetteur"] != "BOM_TEST" else None),
        ("marker_inside_body_trunc", b"---\nemetteur: \"T\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\ndeb\n<!-- FIN_TEXTE_APLATI -->\nSUITE PERDUE\n<!-- FIN_TEXTE_APLATI -->\n",
         lambda r: ("truncation", "HIGH", f"Marqueur FIN dans le corps tronque silencieusement 'SUITE PERDUE' : {r['flat_text']!r}") if "SUITE PERDUE" not in r["flat_text"] else None),
        ("missing_end_marker", b"---\nemetteur: \"T\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nsans fin", None),
        ("huge_200k_repeated", b"---\nemetteur: \"HUGE\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\n" + (b"ligne repetee 1234567890\n" * 8000) + b"<!-- FIN_TEXTE_APLATI -->\n", None),
        ("huge_no_end_fm_redos", b"---\n" + (b"k: v\n" * 20000), None),
        ("crlf_endings", b"---\r\nemetteur: \"CRLF\"\r\n---\r\n\r\n<!-- DEBUT_TEXTE_APLATI -->\r\nbody\r\n<!-- FIN_TEXTE_APLATI -->\r\n",
         lambda r: ("bad_output", "MEDIUM", f"CRLF échoue à parser le frontmatter -> {r['emetteur']!r}") if r["emetteur"] != "CRLF" else None),
        ("non_dict_json_val", b"---\nlots_inclus: \"not_a_list\"\npage_debut: \"abc\"\n---\n\n<!-- DEBUT_TEXTE_APLATI -->\nt\n<!-- FIN_TEXTE_APLATI -->\n", None),
    ]
    for cid, payload, chk in md_cases:
        fp = md_dir / f"{cid}.md"
        fp.write_bytes(payload)
        fr.run_case(
            case_id=f"rms_parse_{cid}",
            module=mod,
            function="parse_md_to_unit",
            input_val=f"{cid}.md ({len(payload)}B)",
            fn=lambda p=fp: rms.parse_md_to_unit(p),
            check=chk,
        )

    # 20 MD fuzzés aléatoires
    for i in range(20):
        txt = _rand_str(fr.rng, 0, 400)
        fm = f"---\nemetteur: {txt[:30]!r}\npage_debut: {fr.rng.choice(['1', 'null', 'bad', '-3'])}\nis_continuation: {fr.rng.choice(['true', 'false', 'False', 'yes'])}\n---\n{txt}"
        fp = md_dir / f"fuzz_{i:02d}.md"
        fp.write_text(fm, encoding="utf-8", errors="surrogatepass")
        fr.run_case(
            case_id=f"rms_parse_fuzz_{i:02d}",
            module=mod,
            function="parse_md_to_unit",
            input_val=f"fuzz_{i:02d}.md",
            fn=lambda p=fp: rms.parse_md_to_unit(p),
        )

    # 3D. _chunk_group_index edge case (autorité contenant _p01_ / _c02_)
    for cid, fname, chk in [
        ("normal", "N4552_RES_u001_d01_lot1_p02_MIN_FIN.md", None),
        ("aut_contains_p99", "N4552_RES_u001_d01_lot1_p02_DIR_p99_X.md",
         lambda r: ("bad_output", "HIGH", f"Regex greedy capture '_p99_' dans le nom d'autorité au lieu de '_p02_' : {r!r}") if r and r[1] != 2 else None),
        ("aut_contains_c05", "N4552_RES_u001_d01_lot1_c01_AG_c05_Y.md",
         lambda r: ("bad_output", "HIGH", f"Regex greedy capture '_c05_' au lieu de '_c01_' : {r!r}") if r and r[1] != 1 else None),
        ("empty", "", None),
        ("none", None, None),
    ]:
        fr.run_case(
            case_id=f"rms_cgi_{cid}",
            module=mod,
            function="_chunk_group_index",
            input_val=fname,
            fn=lambda x=fname: rms._chunk_group_index(x),
            check=chk,
        )

    # 3E. _is_pdf_intact et split_pdf_to_md sur PDFs corrompus / vides
    p_corrupt = md_dir / "Quotidien N°4552_bis.pdf"
    p_corrupt.write_bytes(b"%PDF-1.4\ntruncated")
    p_empty = md_dir / "Quotidien N°4565-4566.pdf"
    p_empty.write_bytes(b"")
    fr.run_case(
        case_id="rms_intact_corrupt",
        module=mod,
        function="_is_pdf_intact",
        input_val=p_corrupt.name,
        fn=lambda: rms._is_pdf_intact(p_corrupt),
    )
    fr.run_case(
        case_id="rms_split_corrupt",
        module=mod,
        function="split_pdf_to_md",
        input_val=p_corrupt.name,
        fn=lambda: rms.split_pdf_to_md(str(p_corrupt), "Quotidien N°4552_bis", "2027", base_dir=tmp_dir / "q"),
    )
    fr.run_case(
        case_id="rms_split_empty",
        module=mod,
        function="split_pdf_to_md",
        input_val=p_empty.name,
        fn=lambda: rms.split_pdf_to_md(str(p_empty), "Quotidien N°4565-4566", "2027", base_dir=tmp_dir / "q"),
    )

    # 3F. _slugify
    for cid, inp in [("none", None), ("empty", ""), ("punct", "!!!???///"), ("null", "A\x00B"), ("unicode", "Ministère Éducation 2027"), ("huge", "X" * 5000)]:
        fr.run_case(
            case_id=f"rms_slug_{cid}",
            module=mod,
            function="_slugify",
            input_val=inp,
            fn=lambda x=inp: rms._slugify(x),
        )


def fuzz_agent_extracteur_communiques(fr: FuzzRunner) -> None:
    mod = "agent_extracteur_communiques"

    # 4A. _normalize_bulletin_key
    norm_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("bis_parens", "4552 (bis)", lambda r: ("bad_output", "MEDIUM", r) if r != "4552_bis" else None),
        ("double_us", "4560_4561", lambda r: ("bad_output", "MEDIUM", r) if r != "4560_4561" else None),
        ("double_hyphen", "4560-4561", lambda r: ("bad_output", "MEDIUM", f"Tiret non normalisé en underscore (incohérence avec 4560_4561) : {r!r}") if r != "4560_4561" else None),
        ("quotidien_prefix", "Quotidien N°4552", lambda r: ("bad_output", "MEDIUM", r) if r != "4552" else None),
        ("novembre_strip_n", "Novembre_2026", lambda r: ("bad_output", "HIGH", f"Regex n[°o]?_? tronque le 'No' de 'Novembre' -> {r!r}") if r == "vembre_2026" else None),
        ("null_byte", "4552\x00bis", lambda r: ("bad_output", "HIGH", f"Null byte non retiré : {r!r}") if "\x00" in r else None),
        ("path_traversal", "../../../etc/passwd", lambda r: ("bad_output", "HIGH", f"Caractères de traversal conservés : {r!r}") if ".." in r or "/" in r else None),
        ("n_only", "N°", None),
        ("empty", "", None),
        ("none", None, None),
        ("int_val", 4552, None),
        ("huge", "Quotidien N° " + "4" * 10000, None),
    ]
    for cid, inp, chk in norm_cases:
        fr.run_case(
            case_id=f"aec_norm_{cid}",
            module=mod,
            function="_normalize_bulletin_key",
            input_val=inp,
            fn=lambda x=inp: aec._normalize_bulletin_key(x),
            check=chk,
        )

    # 4B. extraire_date_parution (template 2024 vs 2027)
    date_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("template_2024_only", "N°3827 – lundi 04 Mars 2024", lambda r: ("false_positive", "HIGH", f"A retourné la date template 2024 : {r!r}") if "2024" in r else None),
        ("template_2024_plus_2027", "N°3827 – lundi 04 Mars 2024\nN°4600 – lundi 04 janvier 2027",
         lambda r: ("bad_output", "HIGH", f"Attendu date 2027, obtenu {r!r}") if "2027" not in r else None),
        ("real_2027_emdash", "N°4600 — lundi 04 janvier 2027",
         lambda r: ("bad_output", "MEDIUM", f"Em-dash '—' non géré, perd le jour de semaine : {r!r}") if "lundi" not in r.lower() else None),
        ("fp_non_month_2027", "Budget estimé : 50 millions 2027",
         lambda r: ("false_positive", "HIGH", f"Fallback extrait un mot non-mois comme date : {r!r}") if r == "50 millions 2027" else None),
        ("fp_invalid_day", "Article 99 alinea 2027",
         lambda r: ("false_positive", "HIGH", f"Fallback accepte jour 99 et mot non-mois : {r!r}") if r == "99 alinea 2027" else None),
        ("cesure_decembre_no_accent", "N°4600 – mercredi 15 d ecembre 2027", None),
        ("cesure_octobre", "N°4600 – jeudi 14 o ctobre 2027",
         lambda r: ("bad_output", "MEDIUM", f"Césure octobre mal gérée : {r!r}") if "octobre" not in r.lower() else None),
        ("real_2024_skipped", "N°3900 – vendredi 12 mai 2024", None),
        ("empty", "", None),
        ("none", None, None),
        ("non_str_int", 20270101, None),
        ("null_bytes", "N°4600 – lundi 04\x00janvier 2027", None),
        ("huge_50k", "x " * 25000 + "N°4600 – lundi 04 janvier 2027", None),
    ]
    for cid, txt, chk in date_cases:
        fr.run_case(
            case_id=f"aec_date_{cid}",
            module=mod,
            function="extraire_date_parution",
            input_val=txt,
            fn=lambda x=txt: aec.extraire_date_parution("dummy.pdf", x),
            check=chk,
        )

    # 4C. segment_text_communiques (faux positifs, null bytes, types, fuzz)
    seg_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("fp_non_communique_single", [
            "Attributaire : SARL X | Montant : non communiqué dans le tableau des résultats officiels du ministère."
        ], lambda r: ("false_positive", "HIGH", f"Faux positif sur 'non communiqué' : {r!r}") if r else None),
        ("fp_non_communique_double_space", [
            "Attributaire : SARL X | Montants : non  communiqués aux candidats lors de la séance publique."
        ], lambda r: ("false_positive", "HIGH", f"Double espace + pluriel 'non  communiqués' contourne lookbehind (?<!non\\s) : {r!r}") if r else None),
        ("fp_communique_par", [
            "Le résultat a été communiqué par le directeur général lors de la réunion officielle du comité."
        ], lambda r: ("false_positive", "HIGH", f"Faux positif sur 'communiqué par' : {r!r}") if r else None),
        ("fp_ete_communique", [
            "Le montant prévisionnel n'a pas été communiqué aux candidats lors de l'ouverture publique des plis."
        ], lambda r: ("false_positive", "HIGH", f"Faux positif sur 'été communiqué aux candidats' : {r!r}") if r else None),
        ("fp_montant_communique", [
            "Montant communiqué : 15 000 000 FCFA TTC pour le lot unique de travaux de voirie urbaine."
        ], lambda r: ("false_positive", "HIGH", f"Faux positif sur 'Montant communiqué' : {r!r}") if r else None),
        ("fp_dossier_communique", [
            "Le dossier a été communiqué à la commission technique d'évaluation des offres pour examen approfondi."
        ], lambda r: ("false_positive", "HIGH", f"Faux positif sur 'communiqué à la commission' : {r!r}") if r else None),
        ("true_positive_basic", [
            "MINISTERE DES FINANCES",
            "COMMUNIQUÉ",
            "Il est porté à la connaissance des soumissionnaires que la date limite est prorogée au 30 janvier 2027.",
        ], lambda r: ("false_negative", "HIGH", "A raté un vrai communiqué") if not r else None),
        ("two_short_close_triggers", [
            "COMMUNIQUÉ",
            "Report du dossier DAO-001 au 20 janvier 2027 pour tous les candidats intéressés.",
            "ERRATUM",
            "Correction de la référence DAO-002 relative aux fournitures de bureau du ministère.",
        ], lambda r: ("bad_output", "MEDIUM", f"Deduplication <= 2 lignes fusionne 2 communiqués distincts : len={len(r)}") if len(r) < 2 else None),
        ("line_none", [None, "COMMUNIQUÉ", "Texte long de test pour vérifier le comportement avec None dans la liste."], None),
        ("line_int", [12345, "COMMUNIQUÉ", "Texte long de test avec un entier dans les lignes."], None),
        ("lines_is_str", "COMMUNIQUÉ de presse très long pour tester un mauvais type", None),
        ("empty_list", [], None),
        ("null_bytes", ["COMMUNIQUÉ\x00", "Texte contenant\x00des octets nuls suffisamment long pour passer le seuil de 60 caractères."], None),
        ("huge_line_20k", ["COMMUNIQUÉ " + "A" * 20000], None),
    ]
    for cid, lines, chk in seg_cases:
        fr.run_case(
            case_id=f"aec_seg_{cid}",
            module=mod,
            function="segment_text_communiques",
            input_val=lines,
            fn=lambda x=lines: aec.segment_text_communiques(x),
            check=chk,
        )

    # 30 fuzz aléatoires sur segment_text_communiques
    words = [
        "non", "communiqué", "communiqués", "par", "aux", "à", "REPORT", "DE", "DATE",
        "ERRATUM", "ADDITIF", "RECTIFICATIF", "MINISTERE", "AVIS", "montant", "été",
        "dossier", "ARCOP", "DÉCISION", "PROROGATION", "\x00", " ", "2027", "DAO-01",
    ]
    for i in range(30):
        lines = [" ".join(fr.rng.choice(words) for _ in range(fr.rng.randint(1, 14))) for _ in range(fr.rng.randint(0, 12))]
        fr.run_case(
            case_id=f"aec_seg_fuzz_{i:02d}",
            module=mod,
            function="segment_text_communiques",
            input_val=lines,
            fn=lambda x=lines: aec.segment_text_communiques(x),
        )

    # 4D. classify_raw_type
    cls_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("negation_report", "Communiqué — aucun report de date n'est accordé aux candidats.",
         lambda r: ("false_positive", "MEDIUM", f"Négation ignorée, classé {r!r}") if r == "REPORT_DE_DATE" else None),
        ("negation_annulation", "Communiqué — la demande d'annulation a été rejetée par l'autorité.",
         lambda r: ("false_positive", "MEDIUM", f"Négation/rejet ignoré, classé {r!r}") if r == "ANNULATION" else None),
        ("rectificatif_of_annulation", "RECTIFICATIF portant sur l'avis d'annulation du marché DAO-01.", None),
        ("nfd_accent", "DE\u0301CISION DE L'ARCOP PORTANT SUR UN RECOURS",
         lambda r: ("false_negative", "MEDIUM", f"Accent NFD non reconnu -> {r!r}") if r != "DECISION_ARCOP" else None),
        ("none_input", None, None),
        ("int_input", 123, None),
        ("list_input", ["ANNULATION"], None),
        ("empty", "", None),
        ("null_byte", "A\x00ANNULATION", None),
        ("huge_50k", "blabla " * 7000 + "ERRATUM", None),
    ]
    for cid, txt, chk in cls_cases:
        fr.run_case(
            case_id=f"aec_cls_{cid}",
            module=mod,
            function="classify_raw_type",
            input_val=txt,
            fn=lambda x=txt: aec.classify_raw_type(x),
            check=chk,
        )

    # 20 fuzz aléatoires sur classify_raw_type
    for i in range(20):
        txt = _rand_str(fr.rng, 0, 200)
        fr.run_case(
            case_id=f"aec_cls_fuzz_{i:02d}",
            module=mod,
            function="classify_raw_type",
            input_val=txt,
            fn=lambda x=txt: aec.classify_raw_type(x),
        )


def fuzz_ingest_bulletin(fr: FuzzRunner) -> None:
    mod = "ingest_bulletin"

    # 5A. parse_frontmatter
    fm_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("empty_key", "---\n: orphan_value\n---\nbody",
         lambda r: ("bad_output", "MEDIUM", f"Insère une clé vide '' dans meta : {r!r}") if "" in r else None),
        ("colon_in_val", "---\nobjet: Travaux: lot 1: voirie\n---\nbody",
         lambda r: ("bad_output", "MEDIUM", f"Valeur avec ':' tronquée : {r!r}") if r.get("objet") != "Travaux: lot 1: voirie" else None),
        ("bom_utf8", "\ufeff---\nid: AVIS_001\nobjet: Test\n---\nbody",
         lambda r: ("bad_output", "HIGH", f"BOM UTF-8 casse parse_frontmatter -> {r!r}") if r.get("id") != "AVIS_001" else None),
        ("multiline_yaml", "---\nobjet: |\n  Ligne 1\n  Ligne 2\nautorite: MIN\n---\nbody",
         lambda r: ("bad_output", "MEDIUM", f"YAML multiligne '|' non supporté : {r!r}") if r.get("objet") == "|" else None),
        ("yaml_list", "---\ntags:\n  - btp\n  - route\n---\nbody",
         lambda r: ("bad_output", "MEDIUM", f"Liste YAML perdue : {r!r}") if r.get("tags") == "" else None),
        ("body_hr_leak", "---\nid: A1\nbody_line: ok\nNote: pas du yaml\n---",
         lambda r: None),
        ("unclosed_hr_body", "---\nid: A1\n\nContenu avec http://example.com\n\n---\nSuite",
         lambda r: ("false_positive", "HIGH", f"Capture le corps jusqu'au --- suivant (http dans meta!) : {r!r}") if "Contenu avec http" in r else None),
        ("unterminated_quote", "---\nobjet: 'non fermé\n---\nbody", None),
        ("empty_fm_tight", "---\n---\nbody", None),
        ("empty_fm_blank", "---\n\n---\nbody", None),
        ("unicode_extreme", "---\nobjet: 📄🔥 \u200b\u202eاختبار\nautorite: \"M\x00I\x07N\"\n---\n", None),
        ("surrogate", "---\nobjet: \ud800\udfff\n---\n", None),
        ("none_input", None, None),
        ("bytes_input", b"---\nid: 1\n---\n", None),
        ("int_input", 42, None),
        ("huge_no_close_redos", "---\n" + "k: v\n" * 15000, None),
        ("huge_value_50k", "---\nobjet: " + "A" * 50000 + "\n---\n", None),
    ]
    for cid, raw, chk in fm_cases:
        fr.run_case(
            case_id=f"ib_fm_{cid}",
            module=mod,
            function="parse_frontmatter",
            input_val=raw,
            fn=lambda x=raw: ib.parse_frontmatter(x),
            check=chk,
        )

    # 25 fuzz aléatoires sur parse_frontmatter
    for i in range(25):
        raw = fr.rng.choice(["---\n", "\ufeff---\n", ""]) + _rand_str(fr.rng, 0, 250) + fr.rng.choice(["\n---", "\r\n---", ""])
        fr.run_case(
            case_id=f"ib_fm_fuzz_{i:02d}",
            module=mod,
            function="parse_frontmatter",
            input_val=raw,
            fn=lambda x=raw: ib.parse_frontmatter(x),
        )

    # 5B. detect_type_procedure
    tp_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("fp_chambre_ami", "Réhabilitation d'une chambre d'ami au dispensaire.",
         lambda r: ("false_positive", "HIGH", f"'d\\'ami ' matche 'ami ' -> classé {r!r} !") if r == "Avis à manifestation d'intérêt" else None),
        ("fp_manifestation_protest", "Suite à une manifestation de protestation, le chantier est suspendu.",
         lambda r: ("false_positive", "MEDIUM", f"'manifestation d' sans 'intérêt' -> classé {r!r}") if r == "Avis à manifestation d'intérêt" else None),
        ("fn_ami_eol", "Publication d'un AMI",
         lambda r: ("false_negative", "MEDIUM", f"'AMI' en fin de chaîne raté -> {r!r}") if r != "Avis à manifestation d'intérêt" else None),
        ("fn_ami_colon", "AMI: Recrutement d'un consultant",
         lambda r: ("false_negative", "MEDIUM", f"'AMI:' raté -> {r!r}") if r != "Avis à manifestation d'intérêt" else None),
        ("fn_ami_parens", "Recrutement (AMI) d'un cabinet d'audit",
         lambda r: ("false_negative", "MEDIUM", f"'(AMI)' raté -> {r!r}") if r != "Avis à manifestation d'intérêt" else None),
        ("fn_ao_international_no_ouvert", "Avis d'appel d'offres international pour travaux routiers.",
         lambda r: ("bad_output", "MEDIUM", f"Sans 'ouvert', rétrogradé en {r!r}") if "international" not in r.lower() else None),
        ("nbsp_in_ao", "Avis d'appel\xa0d'offres ouvert national", None),
        ("empty", "", None),
        ("garbage", "###$$$\x00🔥", None),
        ("none_input", None, None),
        ("int_input", 999, None),
        ("huge_50k", "blabla " * 7000 + "demande de prix", None),
    ]
    for cid, txt, chk in tp_cases:
        fr.run_case(
            case_id=f"ib_tp_{cid}",
            module=mod,
            function="detect_type_procedure",
            input_val=txt,
            fn=lambda x=txt: ib.detect_type_procedure(x),
            check=chk,
        )

    # 15 fuzz aléatoires
    for i in range(15):
        txt = _rand_str(fr.rng, 0, 150)
        fr.run_case(
            case_id=f"ib_tp_fuzz_{i:02d}",
            module=mod,
            function="detect_type_procedure",
            input_val=txt,
            fn=lambda x=txt: ib.detect_type_procedure(x),
        )


def fuzz_llm_helpers(fr: FuzzRunner) -> None:
    mod_leb = "llm_extract_bulletin"
    mod_lc = "llm_client"

    # 6A. _bulletin_digits
    for cid, inp, chk in [
        ("none", None, lambda r: ("bad_output", "HIGH", f"None transformé en chaîne littérale {r!r} !") if r == "None" else None),
        ("empty", "", None),
        ("hyphen", "4565-4566", lambda r: ("bad_output", "HIGH", f"Tiret supprimé, 4565-4566 devient {r!r} !") if r == "45654566" else None),
        ("bis_parens", "Quotidien N°4552 (bis)", None),
        ("ter", "4552 ter", None),
        ("zero", "N° 0000", None),
        ("novembre", "Novembre 2026", lambda r: ("bad_output", "HIGH", f"Prefix regex tronque 'No' de 'Novembre' -> {r!r}") if r == "vembre_2026" else None),
        ("punct_only", "../..", lambda r: ("bad_output", "HIGH", f"Fallback renvoie entrée brute non sanitizée : {r!r}") if ".." in r else None),
        ("spaces_only", "   ", lambda r: ("bad_output", "MEDIUM", f"Fallback renvoie espaces : {r!r}") if r == "   " else None),
        ("list_val", ["4552"], None),
        ("dict_val", {"n": 4552}, None),
        ("fullwidth", "４５５２", None),
        ("null_byte", "4552\x00bis", None),
        ("huge", "4" * 10000, None),
    ]:
        fr.run_case(
            case_id=f"leb_bd_{cid}",
            module=mod_leb,
            function="_bulletin_digits",
            input_val=inp,
            fn=lambda x=inp: leb._bulletin_digits(x),
            check=chk,
        )

    # 6B. _bulletin_exact_variants
    for cid, inp, chk in [
        ("none", None, lambda r: ("bad_output", "HIGH", f"Contient variante 'None' / 'Quotidien N°None' : {r!r}") if "None" in r else None),
        ("empty", "", lambda r: ("bad_output", "HIGH", f"Contient variante vide '' : {r!r}") if "" in r else None),
        ("hyphen", "4565-4566", lambda r: ("bad_output", "HIGH", f"Transforme 4565-4566 en 45654566 : {r!r}") if "45654566" in r else None),
        ("bis", "4552_bis", None),
        ("part2", "4552_part2", None),
    ]:
        fr.run_case(
            case_id=f"leb_bvar_{cid}",
            module=mod_leb,
            function="_bulletin_exact_variants",
            input_val=inp,
            fn=lambda x=inp: leb._bulletin_exact_variants(x),
            check=chk,
        )

    # 6C. _to_int
    to_int_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("nan", float("nan"), None),
        ("pos_inf", float("inf"), None),
        ("neg_inf", float("-inf"), None),
        ("neg_str", "-500", lambda r: ("bad_output", "HIGH", f"Signe '-' supprimé : '-500' -> {r!r} !") if r == 500 else None),
        ("decimal_str", "12.50", lambda r: ("bad_output", "HIGH", f"Point décimal supprimé (×100 !) : '12.50' -> {r!r}") if r == 1250 else None),
        ("decimal_comma", "12,500.00", lambda r: ("bad_output", "HIGH", f"Inflation ×100 sur décimale : '12,500.00' -> {r!r}") if r == 1250000 else None),
        ("sci_notation", "1.5e6", lambda r: ("bad_output", "HIGH", f"Notation scientifique détruite : '1.5e6' -> {r!r}") if r == 156 else None),
        ("lot_prefix_amount", "Lot 1: 500 000", lambda r: ("bad_output", "HIGH", f"Fusionne numéro de lot et montant : -> {r!r}") if r == 1500000 else None),
        ("dict_val", {"a": 123}, lambda r: ("bad_output", "HIGH", f"Extrait un entier absurde depuis un dict : {r!r}") if r == 123 else None),
        ("list_val", [1, 2], lambda r: ("bad_output", "HIGH", f"Extrait un entier absurde depuis une list : {r!r}") if r == 12 else None),
        ("bool_true", True, lambda r: ("bad_output", "MEDIUM", r) if r is not None else None),
        ("bool_false", False, lambda r: ("bad_output", "MEDIUM", r) if r is not None else None),
        ("neg_float", -1.5, lambda r: ("bad_output", "MEDIUM", r) if r is not None else None),
        ("huge_5000_digits", "9" * 5000, None),
        ("huge_50k_mixed", "abc " * 10000 + "12345", None),
        ("arabic_digits", "١٢٣٤", None),
        ("surrogate", "\ud800123", None),
        ("null_byte", "10\x00000", None),
        ("none", None, None),
    ]
    for cid, inp, chk in to_int_cases:
        fr.run_case(
            case_id=f"leb_toint_{cid}",
            module=mod_leb,
            function="_to_int",
            input_val=inp,
            fn=lambda x=inp: leb._to_int(x),
            check=chk,
        )

    # 30 fuzz aléatoires sur _to_int
    for i in range(30):
        inp = fr.rng.choice([
            None, True, False,
            fr.rng.uniform(-1e9, 1e9),
            fr.rng.randint(-10**9, 10**9),
            _rand_str(fr.rng, 0, 40),
            [fr.rng.randint(0, 99)],
            {"v": fr.rng.randint(0, 99)},
        ])
        fr.run_case(
            case_id=f"leb_toint_fuzz_{i:02d}",
            module=mod_leb,
            function="_to_int",
            input_val=inp,
            fn=lambda x=inp: leb._to_int(x),
        )

    # 6D. _lot_int
    for cid, inp, chk in [
        ("bool_true", True, lambda r: ("bad_output", "MEDIUM", f"Retourne un bool (True) au lieu d'un int (1) : type={type(r).__name__}") if type(r) is bool else None),
        ("bool_false", False, None),
        ("neg_int", -5, lambda r: ("bad_output", "HIGH", f"Entier négatif -5 converti en +{r} !") if r == 5 else None),
        ("zero_int", 0, lambda r: ("bad_output", "MEDIUM", f"Attendu default=1, obtenu {r!r}") if r == 0 else None),
        ("zero_str", "0", lambda r: ("bad_output", "MEDIUM", f"Incohérence : _lot_int(0) -> 1 mais _lot_int('0') -> {r!r}") if r == 0 else None),
        ("nan", float("nan"), None),
        ("inf", float("inf"), None),
        ("huge_5000_digits", "9" * 5000, None),
        ("dict_val", {"lot": 3}, None),
        ("list_val", [4, 5], None),
        ("str_lot", "Lot 12 bis", None),
        ("none", None, None),
        ("empty", "", None),
    ]:
        fr.run_case(
            case_id=f"leb_lotint_{cid}",
            module=mod_leb,
            function="_lot_int",
            input_val=inp,
            fn=lambda x=inp: leb._lot_int(x),
            check=chk,
        )

    # 6E. _to_str
    circ: Dict[str, Any] = {}
    circ["self"] = circ
    for cid, inp, chk in [
        ("none", None, None),
        ("empty", "", None),
        ("bytes_in_dict", {"b": b"raw"}, None),
        ("object_in_list", [object()], None),
        ("circular_dict", circ, None),
        ("nan_in_list", [float("nan")], lambda r: ("bad_output", "MEDIUM", f"Produit JSON non strict contenant NaN : {r!r}") if "NaN" in str(r) else None),
        ("surrogate_str", "\ud800", None),
        ("surrogate_list", ["\ud800"], None),
        ("huge_50k", "Z" * 50000, lambda r: ("truncation", "HIGH", f"Chaîne 50k tronquée à {len(r)}") if len(r) != 50000 else None),
        ("bool_false", False, None),
        ("float_zero", 0.0, None),
        ("dict_non_str_key", {1: "a"}, None),
    ]:
        fr.run_case(
            case_id=f"leb_tostr_{cid}",
            module=mod_leb,
            function="_to_str",
            input_val=f"<{cid}>" if cid == "circular_dict" else inp,
            fn=lambda x=inp: leb._to_str(x),
            check=chk,
        )

    # 6F. llm_client._parse_json_robust
    deep_json = '{"a":' * 2000 + '1' + '}' * 2000
    deep_list = '[' * 2000 + '1' + ']' * 2000
    huge_valid = json.dumps({"text": "A" * 50000, "n": 42})
    huge_unclosed_braces = "{" * 50000 + "x"
    huge_prose_no_json = "blah " * 10000

    json_cases: List[Tuple[str, Any, Optional[Callable[[Any], Optional[Tuple[str, str, str]]]]]] = [
        ("empty", "", None),
        ("none", None, None),
        ("non_str_int", 123, None),
        ("non_str_list", [{"a": 1}], None),
        ("non_str_dict", {"a": 1}, None),
        ("deep_nested_obj_2000", deep_json, None),
        ("deep_nested_arr_2000", deep_list, None),
        ("nan_value", '{"budget": NaN}',
         lambda r: ("bad_output", "HIGH", f"Accepte NaN non-standard JSON (qui fait planter _to_int ensuite !) : {r!r}") if r and isinstance(r.get("budget"), float) else None),
        ("inf_value", '{"budget": Infinity}',
         lambda r: ("bad_output", "HIGH", f"Accepte Infinity non-standard JSON (qui fait planter _to_int ensuite !) : {r!r}") if r and isinstance(r.get("budget"), float) else None),
        ("neg_inf_value", '{"budget": -Infinity}',
         lambda r: ("bad_output", "HIGH", f"Accepte -Infinity non-standard JSON : {r!r}") if r and isinstance(r.get("budget"), float) else None),
        ("trailing_comma_corrupts_string", '{"msg": "a, } b"}',
         lambda r: ("bad_output", "HIGH", f"Regex réparation virgule corrompt une chaîne JSON valide : {r!r}") if r and r.get("msg") != "a, } b" else None),
        ("trailing_comma_corrupts_bracket", '{"msg": "x, ] y"}',
         lambda r: ("bad_output", "HIGH", f"Regex réparation virgule corrompt une chaîne JSON valide : {r!r}") if r and r.get("msg") != "x, ] y" else None),
        ("trailing_comma_valid_repair", '{"a": 1, "b": [2, 3,],}', None),
        ("surrogate_escaped", '{"s": "\\ud800"}', None),
        ("surrogate_literal", '{"s": "\ud800"}', None),
        ("ctrl_null_in_string", '{"s": "abc\x00def"}',
         lambda r: ("bad_output", "MEDIUM", f"strict=False accepte un octet nul brut dans le JSON : {r!r}") if r and "\x00" in str(r.get("s")) else None),
        ("fenced_json", '```json\n{"a": 1}\n```', None),
        ("fenced_with_trailing_prose", '```json\n{"a": 1}\n```\nVoici le résultat.', None),
        ("prose_with_brace_before", 'Note {info}: {"a": 1}',
         lambda r: ("false_negative", "MEDIUM", "Accolade dans le texte avant le JSON fait échouer l'extraction regex") if r is None else None),
        ("array_root", '[1, 2, 3]', None),
        ("scalar_str", '"hello"', None),
        ("scalar_null", 'null', None),
        ("huge_valid_50k", huge_valid,
         lambda r: ("truncation", "HIGH", "JSON 50k tronqué ou perdu") if not (r and len(r.get("text", "")) == 50000) else None),
        ("huge_unclosed_braces_50k", huge_unclosed_braces, None),
        ("huge_prose_50k", huge_prose_no_json, None),
        ("multi_obj", '{"a": 1} {"b": 2}', None),
        ("js_comments", '{\n // comment\n "a": 1\n}', None),
    ]
    for cid, payload, chk in json_cases:
        fr.run_case(
            case_id=f"lc_json_{cid}",
            module=mod_lc,
            function="_parse_json_robust",
            input_val=payload,
            fn=lambda x=payload: lc._parse_json_robust(x),
            check=chk,
        )

    # 35 JSON fuzz aléatoires
    for i in range(35):
        mode = fr.rng.choice(["random", "broken_obj", "nested", "unicode"])
        if mode == "random":
            payload = _rand_str(fr.rng, 0, 200)
        elif mode == "broken_obj":
            payload = '{"k": ' + fr.rng.choice(['"val', 'NaN', 'Infinity', '[,]', '{"x":1,}', 'null', '1e309']) + fr.rng.choice(['}', '', '}}', ' trailing'])
        elif mode == "nested":
            depth = fr.rng.randint(1, 50)
            payload = '{"a":' * depth + '"leaf"' + '}' * depth
        else:
            payload = '{"u": "' + _rand_str(fr.rng, 0, 60) + '"}'
        fr.run_case(
            case_id=f"lc_json_fuzz_{i:02d}",
            module=mod_lc,
            function="_parse_json_robust",
            input_val=payload,
            fn=lambda x=payload: lc._parse_json_robust(x),
        )


def run_all_fuzzing(write_report: bool = True) -> Dict[str, Any]:
    fr = FuzzRunner(seed=SEED)
    with tempfile.TemporaryDirectory(prefix="scrapperbf_fuzz_") as td:
        tmp_dir = Path(td)
        fuzz_recuperer_nouveaux_pdf(fr, tmp_dir)
        fuzz_segment_and_crop_avis(fr, tmp_dir)
        fuzz_resultats_md_splitter(fr, tmp_dir)
        fuzz_agent_extracteur_communiques(fr)
        fuzz_ingest_bulletin(fr)
        fuzz_llm_helpers(fr)

    by_sev: Dict[str, int] = {}
    for f in fr.failures:
        by_sev[f["severity"]] = by_sev.get(f["severity"], 0) + 1

    report: Dict[str, Any] = {
        "total_cases": fr.total_cases,
        "passed": fr.passed,
        "failures_found": len(fr.failures),
        "crashes": len(fr.crashes),
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "seed": fr.seed,
        "by_severity": by_sev,
        "by_module": fr.by_module,
        "crash_details": fr.crashes,
        "all_failures": fr.failures,
    }
    if write_report:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


class TestPDFExtractionFuzzer(unittest.TestCase):
    """Enveloppe unittest/pytest : garantit >= 200 cas exécutés et écrit logs/fuzzer_report.json."""

    def test_fuzzer_runs_hermetically(self) -> None:
        report = run_all_fuzzing(write_report=True)
        self.assertGreaterEqual(report["total_cases"], 200)
        self.assertTrue(REPORT_PATH.exists())
        # Ce test documente les failles trouvées ; il échoue volontairement si des crashes non gérés existent
        self.assertEqual(
            report["crashes"],
            0,
            f"{report['crashes']} crash(es) non géré(s) trouvé(s) — voir {REPORT_PATH}",
        )


if __name__ == "__main__":
    rep = run_all_fuzzing(write_report=True)
    print(f"=== FUZZER REPORT (seed={rep['seed']}) ===")
    print(f"Total cases    : {rep['total_cases']}")
    print(f"Passed         : {rep['passed']}")
    print(f"Failures found : {rep['failures_found']}")
    print(f"Crashes        : {rep['crashes']}")
    print(f"By severity    : {rep['by_severity']}")
    print(f"Report saved   : {REPORT_PATH}")
    print("\n--- CRASHES ---")
    for c in rep["crash_details"]:
        print(f"  [{c['severity']}] {c['module']}.{c['function']} | {c['case_id']} | {c['detail']}")
    print("\n--- NON-CRASH FAILURES ---")
    crash_ids = {c["case_id"] for c in rep["crash_details"]}
    for f in rep["all_failures"]:
        if f["case_id"] not in crash_ids:
            print(f"  [{f['severity']}] ({f['category']}) {f['module']}.{f['function']} | {f['case_id']} | {f['detail']}")
