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
  - archive « classée » -> clé miroir du chemin relatif à ``CLASSES_DIR``, p.ex.
    ``2026/12/Semaine_49/Quotidien N°4547.pdf`` et les MD associés sous le même préfixe.
"""
from __future__ import annotations

import logging
import mimetypes
import os
import threading
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)
_CLIENT_LOCK = threading.Lock()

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
    """Renvoie (et mémoïse de façon thread-safe) le client S3 R2, ou None si indisponible."""
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is not None:
            return _CLIENT
        if not available():
            return None
        try:
            import boto3  # noqa: WPS433
            from botocore.config import Config
        except Exception:  # noqa: BLE001
            return None
        try:
            read_timeout = max(10, int(os.getenv("R2_READ_TIMEOUT", "120")))
        except ValueError:
            read_timeout = 120
        _CLIENT = boto3.client(
            "s3",
            endpoint_url=f"https://{_cfg.R2_ACCOUNT_ID}.r2.cloudflarestorage.com",
            aws_access_key_id=_cfg.R2_ACCESS_KEY_ID,
            aws_secret_access_key=_cfg.R2_SECRET_ACCESS_KEY,
            region_name="auto",
            config=Config(
                connect_timeout=10,
                read_timeout=read_timeout,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )
        return _CLIENT


def object_status(key: str) -> str:
    """Statut d'un objet dans R2 : 'exists', 'missing' (404 uniquement) ou 'error'."""
    s3 = _client()
    if s3 is None:
        return "error"
    try:
        s3.head_object(Bucket=_cfg.R2_BUCKET, Key=key)
        return "exists"
    except Exception as exc:  # noqa: BLE001
        code = ""
        resp = getattr(exc, "response", None)
        if isinstance(resp, dict):
            code = str((resp.get("Error") or {}).get("Code") or "")
        if code in ("404", "NoSuchKey", "NotFound"):
            return "missing"
        _log.warning("r2_storage.object_exists(%s): %s", key, exc)
        return "error"


def object_exists(key: str) -> bool:
    """Vrai si l'objet existe déjà dans le bucket (False si absent ou erreur)."""
    return object_status(key) == "exists"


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

    Idempotent : saute seulement si l'objet existe déjà avec la même taille (sauf ``force=True``).
    Vérifie la taille distante après upload. Renvoie True seulement si présent et valide.
    """
    s3 = _client()
    if s3 is None:
        return False
    p = Path(local_path)
    if not p.is_file():
        return False
    local_size = p.stat().st_size
    try:
        if not force:
            try:
                head = s3.head_object(Bucket=_cfg.R2_BUCKET, Key=key)
                remote_size = head.get("ContentLength")
                if remote_size is not None and int(remote_size) == local_size:
                    return True
                _log.info("r2_storage.upload_file(%s): taille distante (%s) != locale (%s), ré-upload.", key, remote_size, local_size)
            except Exception as head_exc:  # noqa: BLE001
                code = ""
                resp = getattr(head_exc, "response", None)
                if isinstance(resp, dict):
                    code = str((resp.get("Error") or {}).get("Code") or "")
                if code not in ("404", "NoSuchKey", "NotFound"):
                    _log.warning("r2_storage.upload_file(%s) head_object: %s", key, head_exc)
        s3.upload_file(
            str(p), _cfg.R2_BUCKET, key,
            ExtraArgs={"ContentType": _content_type(p)},
        )
        # Vérification post-upload de la taille distante (sans bloquer les mocks).
        try:
            head_after = s3.head_object(Bucket=_cfg.R2_BUCKET, Key=key)
            if isinstance(head_after, dict) and head_after.get("ContentLength") is not None:
                remote_after = int(head_after["ContentLength"])
                if remote_after != local_size:
                    _log.warning("r2_storage.upload_file(%s): taille post-upload (%s) != locale (%s).", key, remote_after, local_size)
                    return False
        except Exception as verify_exc:  # noqa: BLE001
            _log.warning("r2_storage.upload_file(%s) vérification post-upload: %s", key, verify_exc)
        return True
    except Exception as exc:  # noqa: BLE001
        _log.warning("r2_storage.upload_file(%s -> %s): %s", p, key, exc)
        return False


def download_file(key: str, dest_path, *, expect_pdf: bool = False) -> bool:
    """Télécharge atomiquement l'objet R2 ``key`` vers ``dest_path`` (.tmp puis os.replace)."""
    s3 = _client()
    if s3 is None:
        return False
    dest = Path(dest_path)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(_cfg.R2_BUCKET, key, str(tmp))
        if not tmp.is_file() or tmp.stat().st_size <= 0:
            tmp.unlink(missing_ok=True)
            _log.warning("r2_storage.download_file(%s): fichier téléchargé vide.", key)
            return False
        if expect_pdf:
            with tmp.open("rb") as fh:
                head = fh.read(5)
            if head != b"%PDF-":
                tmp.unlink(missing_ok=True)
                _log.warning("r2_storage.download_file(%s): en-tête PDF invalide (%r).", key, head)
                return False
        os.replace(tmp, dest)
        return dest.is_file() and dest.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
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
