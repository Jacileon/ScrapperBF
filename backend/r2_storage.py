# -*- coding: utf-8 -*-
"""
backend/r2_storage.py
=====================
Petit helper réutilisable pour stocker des fichiers (PDF, MD, …) dans le bucket
PRIVÉ Cloudflare R2, en miroir de l'arborescence classée locale.

Sécurité : les clés R2 sont lues UNIQUEMENT depuis l'environnement via
``backend.config`` (jamais codées en dur, jamais committées).

Conception « sans régression » :
  - si R2 n'est pas configuré (``config.r2_configured()`` faux) ou si boto3 n'est
    pas installé, toutes les fonctions d'écriture sont des NO-OP qui renvoient
    False sans lever d'exception — le pipeline continue de tourner en local.
  - idempotent : ``upload_file`` saute un objet déjà présent (sauf force=True).

Clés d'objet R2 :
  - PDF servi en prod  -> clé plate ``Quotidien N°{num}.pdf`` (compatible avec
    les 417 PDF déjà envoyés et le resolver de la route /bulletins_pdf).
  - archive « classée » -> clé miroir du chemin local, p.ex.
    ``telechargements_pdf_classes/2026/12/Semaine_49/Quotidien N°4547.pdf``
    et les MD associés sous le même préfixe.
"""
from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

try:  # import paresseux : le module reste importable même hors contexte backend
    from backend import config as _cfg
except Exception:  # noqa: BLE001
    import config as _cfg  # type: ignore

_CLIENT = None  # client boto3 mémoïsé


def available() -> bool:
    """Vrai si R2 est configuré ET boto3 importable (sinon tout est no-op)."""
    if not _cfg.r2_configured():
        return False
    try:
        import boto3  # noqa: F401,WPS433
        return True
    except Exception:  # noqa: BLE001
        return False


def _client():
    """Renvoie (et mémoïse) le client S3 R2, ou None si indisponible."""
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    if not available():
        return None
    try:
        import boto3  # noqa: WPS433
        from botocore.config import Config
    except Exception:  # noqa: BLE001
        return None
    _CLIENT = boto3.client(
        "s3",
        endpoint_url=f"https://{_cfg.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
        aws_access_key_id=_cfg.R2_ACCESS_KEY_ID,
        aws_secret_access_key=_cfg.R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=Config(
            connect_timeout=10,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )
    return _CLIENT


def object_exists(key: str) -> bool:
    """Vrai si l'objet existe déjà dans le bucket (False si R2 indisponible)."""
    s3 = _client()
    if s3 is None:
        return False
    try:
        s3.head_object(Bucket=_cfg.R2_BUCKET, Key=key)
        return True
    except Exception as exc:  # noqa: BLE001
        code = ""
        resp = getattr(exc, "response", None)
        if isinstance(resp, dict):
            code = str((resp.get("Error") or {}).get("Code") or "")
        if code not in ("404", "NoSuchKey", "NotFound"):
            _log.warning("r2_storage.object_exists(%s): %s", key, exc)
        return False


def _content_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    if guessed:
        return guessed
    if path.suffix.lower() == ".md":
        return "text/markdown; charset=utf-8"
    if path.suffix.lower() == ".pdf":
        return "application/pdf"
    return "application/octet-stream"


def upload_file(local_path, key: str, *, force: bool = False) -> bool:
    """Téléverse ``local_path`` sous la clé ``key``. No-op (False) si R2 off.

    Idempotent : saute si l'objet existe déjà (sauf ``force=True``).
    Renvoie True seulement si l'objet est présent dans R2 à la sortie.
    """
    s3 = _client()
    if s3 is None:
        return False
    p = Path(local_path)
    if not p.is_file():
        return False
    try:
        if not force and object_exists(key):
            return True
        s3.upload_file(
            str(p), _cfg.R2_BUCKET, key,
            ExtraArgs={"ContentType": _content_type(p)},
        )
        return True
    except Exception as exc:  # noqa: BLE001
        _log.warning("r2_storage.upload_file(%s -> %s): %s", p, key, exc)
        return False


def download_file(key: str, dest_path) -> bool:
    """Télécharge l'objet R2 ``key`` vers ``dest_path``. Renvoie True en cas de succès."""
    s3 = _client()
    if s3 is None:
        return False
    dest = Path(dest_path)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(_cfg.R2_BUCKET, key, str(dest))
        return dest.is_file() and dest.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        _log.warning("r2_storage.download_file(%s -> %s): %s", key, dest, exc)
        return False


def classified_key(local_path, base_dir) -> Optional[str]:
    """Clé R2 = chemin de ``local_path`` relatif à ``base_dir`` (séparateurs /).

    Sert à refléter à l'identique l'arborescence classée locale
    (``telechargements_pdf_classes/AAAA/MM/Semaine_SS/…`` et MD au même endroit).
    Renvoie None si ``local_path`` n'est pas sous ``base_dir``.
    """
    try:
        rel = Path(local_path).resolve().relative_to(Path(base_dir).resolve())
    except Exception:  # noqa: BLE001
        return None
    return rel.as_posix()


def upload_tree(local_dir, base_dir, *, force: bool = False,
                suffixes: Optional[tuple] = None) -> int:
    """Téléverse récursivement les fichiers de ``local_dir`` (clés miroir de
    ``base_dir``). ``suffixes`` filtre les extensions (p.ex. ``(".md",)``).
    Renvoie le nombre de fichiers présents dans R2 à la sortie (0 si R2 off).
    """
    if _client() is None:
        return 0
    root = Path(local_dir)
    if not root.is_dir():
        return 0
    count = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if suffixes and p.suffix.lower() not in suffixes:
            continue
        key = classified_key(p, base_dir)
        if key and upload_file(p, key, force=force):
            count += 1
    return count
