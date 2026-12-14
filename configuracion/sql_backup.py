"""
sql_backup.py - Generación y restauración de copias de seguridad en formato SQL
compatible con SQLite y PostgreSQL (Neon Tech), con cifrado autenticado opcional.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import logging
import os
import zlib
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.color import no_style
from django.db import connection, transaction

from almacen.models import Almacen, Estante
from herramienta.models import (
    BitacoraEstado,
    CategoriaHerramienta,
    DetalleMantenimiento,
    DetalleTraslado,
    Herramienta,
    Mantenimiento,
    Proveedor,
    Suministro,
    Traslado,
)
from prestamo.models import DetallePrestamo, DevolucionHerramienta, Prestamo
from usuario.models import Usuario

logger = logging.getLogger(__name__)

# Orden de inserción respetando dependencias de llaves foráneas
MODELOS_ORDEN_INSERCION = [
    Usuario,
    Almacen,
    Estante,
    Proveedor,
    Suministro,
    CategoriaHerramienta,
    Herramienta,
    Prestamo,
    DetallePrestamo,
    DevolucionHerramienta,
    Traslado,
    DetalleTraslado,
    Mantenimiento,
    DetalleMantenimiento,
    BitacoraEstado,
]

TABLAS_VALIDAS = {m._meta.db_table for m in MODELOS_ORDEN_INSERCION}
MAGIC_HEADER = b"SBMENC1:"


# ─────────────────────────────────────────────────────────────
#  Cifrado autenticado (SHA-256 CTR + HMAC-SHA256)
# ─────────────────────────────────────────────────────────────
def _derivar_claves() -> tuple[bytes, bytes]:
    secret = (getattr(settings, "SECRET_KEY", "") or "sbm-default-key").encode("utf-8")
    enc_key = hashlib.sha256(b"sbm-backup-enc:" + secret).digest()
    mac_key = hashlib.sha256(b"sbm-backup-mac:" + secret).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    chunks: list[bytes] = []
    counter = 0
    total = 0
    while total < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        chunks.append(block)
        total += len(block)
        counter += 1
    return b"".join(chunks)[:length]


def cifrar_bytes_backup(plain_bytes: bytes) -> bytes:
    """Comprime y cifra los bytes de la copia de seguridad con HMAC-SHA256."""
    enc_key, mac_key = _derivar_claves()
    compressed = zlib.compress(plain_bytes, level=6)
    nonce = os.urandom(16)
    stream = _keystream(enc_key, nonce, len(compressed))
    ciphertext = bytes(a ^ b for a, b in zip(compressed, stream))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    payload = base64.b64encode(nonce + tag + ciphertext)
    return MAGIC_HEADER + payload


def descifrar_bytes_backup(raw_bytes: bytes) -> bytes:
    """Verifica integridad HMAC y descifra una copia de seguridad generada por cifrar_bytes_backup."""
    if not raw_bytes.startswith(MAGIC_HEADER):
        raise ValueError("El archivo no tiene un encabezado de copia de seguridad cifrada válido.")
    try:
        decoded = base64.b64decode(raw_bytes[len(MAGIC_HEADER):].strip(), validate=True)
    except Exception as exc:
        raise ValueError("El archivo cifrado está corrupto o mal codificado.") from exc

    if len(decoded) < 48:
        raise ValueError("El archivo cifrado está incompleto.")

    nonce = decoded[:16]
    tag = decoded[16:48]
    ciphertext = decoded[48:]

    enc_key, mac_key = _derivar_claves()
    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("No se pudo descifrar la copia: clave incorrecta o archivo alterado.")

    stream = _keystream(enc_key, nonce, len(ciphertext))
    compressed = bytes(a ^ b for a, b in zip(ciphertext, stream))
    try:
        return zlib.decompress(compressed)
    except Exception as exc:
        raise ValueError("No se pudo descomprimir la copia de seguridad descifrada.") from exc


def es_backup_cifrado(raw_bytes: bytes) -> bool:
    return raw_bytes.startswith(MAGIC_HEADER)


# ─────────────────────────────────────────────────────────────
#  Serialización SQL compatible con SQLite y PostgreSQL (Neon)
# ─────────────────────────────────────────────────────────────
def _sql_literal(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, datetime.datetime):
        if val.tzinfo is not None:
            val = val.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return "'" + val.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(val, datetime.date):
        return "'" + val.strftime("%Y-%m-%d") + "'"
    text = str(val).replace("'", "''")
    return f"'{text}'"


def _quote_ident(name: str) -> str:
    safe = name.replace('"', '""')
    return f'"{safe}"'


def generar_sql_backup() -> str:
    """
    Genera un script SQL estándar compatible con SQLite y PostgreSQL (Neon Tech)
    con todas las tablas del sistema en orden de dependencias.
    """
    entorno = "PostgreSQL (Neon)" if connection.vendor == "postgresql" else "SQLite"
    ahora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "-- Sistema de Bodega Minera (SBM) - Copia de Seguridad SQL",
        f"-- Generado: {ahora} | Origen: {entorno}",
        "-- Compatible con: SQLite3 y PostgreSQL (Neon Tech)",
        "",
        "BEGIN;",
        "",
    ]

    # Limpieza en orden inverso de dependencias FK
    for model in reversed(MODELOS_ORDEN_INSERCION):
        tabla = _quote_ident(model._meta.db_table)
        lines.append(f"DELETE FROM {tabla};")
    lines.append("")

    # Inserción en orden de dependencias FK
    for model in MODELOS_ORDEN_INSERCION:
        tabla = _quote_ident(model._meta.db_table)
        fields = list(model._meta.concrete_fields)
        cols_sql = ", ".join(_quote_ident(f.column) for f in fields)
        pk_name = model._meta.pk.attname
        qs = model.objects.all().order_by(pk_name)
        count = 0
        for obj in qs:
            vals_sql = ", ".join(_sql_literal(f.value_from_object(obj)) for f in fields)
            lines.append(f"INSERT INTO {tabla} ({cols_sql}) VALUES ({vals_sql});")
            count += 1
        if count:
            lines.append("")

    lines.append("COMMIT;")
    lines.append("")
    return "\n".join(lines)


def exportar_backup_sql(cifrar: bool = True, guardar_en_disco: bool = True) -> tuple[bytes, str]:
    """
    Exporta la copia de seguridad en formato SQL (.sql o .sql.enc).
    Si guardar_en_disco=True, guarda también una copia en backups/.
    """
    sql_text = generar_sql_backup()
    sql_bytes = sql_text.encode("utf-8")

    sello = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    entorno = "nube" if connection.vendor == "postgresql" else "local"

    if cifrar:
        out_bytes = cifrar_bytes_backup(sql_bytes)
        filename = f"backup_bodega_minera_{entorno}_{sello}.sql.enc"
    else:
        out_bytes = sql_bytes
        filename = f"backup_bodega_minera_{entorno}_{sello}.sql"

    if guardar_en_disco:
        try:
            carpeta = Path(settings.BASE_DIR) / "backups"
            carpeta.mkdir(exist_ok=True)
            (carpeta / filename).write_bytes(out_bytes)
        except Exception as exc:
            logger.warning("No se pudo guardar copia SQL en carpeta backups/: %s", exc)

    return out_bytes, filename


def _split_sql_statements(sql_text: str) -> list[str]:
    """Divide un script SQL en sentencias individuales respetando cadenas entre comillas simples."""
    statements: list[str] = []
    buf: list[str] = []
    in_string = False
    i = 0
    n = len(sql_text)

    while i < n:
        ch = sql_text[i]
        if not in_string:
            if ch == "-" and i + 1 < n and sql_text[i + 1] == "-":
                # Saltar comentario de línea
                while i < n and sql_text[i] != "\n":
                    i += 1
                continue
            if ch == "'":
                in_string = True
                buf.append(ch)
            elif ch == ";":
                stmt = "".join(buf).strip()
                if stmt:
                    statements.append(stmt)
                buf.clear()
            else:
                buf.append(ch)
        else:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and sql_text[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    in_string = False
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _sincronizar_secuencias_bd() -> None:
    try:
        sql_list = connection.ops.sequence_reset_sql(no_style(), MODELOS_ORDEN_INSERCION)
        if sql_list:
            with connection.cursor() as cursor:
                for sql in sql_list:
                    cursor.execute(sql)
    except Exception as exc:
        logger.warning("No fue necesario o falló el reinicio de secuencias: %s", exc)


def _es_sentencia_permitida(stmt: str) -> bool:
    upper = stmt.lstrip().upper()
    if upper in ("BEGIN", "BEGIN TRANSACTION", "COMMIT", "END"):
        return False
    if upper.startswith("DELETE FROM "):
        return any(f'"{t}"' in stmt or f" {t}" in stmt for t in TABLAS_VALIDAS)
    if upper.startswith("INSERT INTO "):
        return any(f'"{t}"' in stmt or f" {t} " in stmt for t in TABLAS_VALIDAS)
    raise ValueError("La copia SQL contiene sentencias no permitidas para restauración.")


def importar_backup_sql(file_obj_or_bytes: Any) -> dict[str, Any]:
    """
    Restaura exactamente una copia de seguridad SQL (.sql o .sql.enc) sobre SQLite o PostgreSQL.
    Elimina cualquier registro creado después de la copia y restablece el estado exacto.
    """
    if isinstance(file_obj_or_bytes, (bytes, bytearray)):
        raw_bytes = bytes(file_obj_or_bytes)
    elif isinstance(file_obj_or_bytes, (str, Path)):
        raw_bytes = Path(file_obj_or_bytes).read_bytes()
    else:
        file_obj_or_bytes.seek(0)
        raw_bytes = file_obj_or_bytes.read()

    cifrado = es_backup_cifrado(raw_bytes)
    if cifrado:
        raw_bytes = descifrar_bytes_backup(raw_bytes)

    try:
        sql_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("El archivo SQL no está codificado en UTF-8 válido.") from exc

    statements = _split_sql_statements(sql_text)
    ejecutables = [s for s in statements if _es_sentencia_permitida(s)]

    if not ejecutables:
        raise ValueError("El archivo no contiene sentencias SQL válidas de copia de seguridad.")

    eliminados = 0
    insertados = 0

    with transaction.atomic():
        with connection.cursor() as cursor:
            for stmt in ejecutables:
                cursor.execute(stmt)
                upper = stmt.lstrip().upper()
                if upper.startswith("DELETE FROM "):
                    eliminados += 1
                elif upper.startswith("INSERT INTO "):
                    insertados += 1

    _sincronizar_secuencias_bd()

    return {
        "modo": "restauracion_completa",
        "formato": "SQL cifrado (.sql.enc)" if cifrado else "SQL (.sql)",
        "total_insertados": insertados,
        "total_tablas_limpiadas": eliminados,
    }


def listar_backups_sistema() -> list[dict[str, Any]]:
    """Lista las copias de seguridad (.sql.enc, .sql y .xlsx) disponibles en backups/."""
    carpeta = Path(settings.BASE_DIR) / "backups"
    if not carpeta.exists():
        return []
    extensiones = (".sql.enc", ".sql", ".xlsx")
    archivos = []
    candidatos = [
        p for p in carpeta.iterdir()
        if p.is_file() and any(p.name.lower().endswith(ext) for ext in extensiones)
    ]
    for f in sorted(candidatos, key=lambda p: p.stat().st_mtime, reverse=True):
        stat = f.stat()
        nombre_lower = f.name.lower()
        if nombre_lower.endswith(".sql.enc"):
            tipo = "SQL Cifrado"
        elif nombre_lower.endswith(".sql"):
            tipo = "SQL"
        else:
            tipo = "Excel"
        archivos.append({
            "nombre": f.name,
            "tipo": tipo,
            "cifrado": nombre_lower.endswith(".sql.enc"),
            "tamano_kb": round(stat.st_size / 1024, 1),
            "fecha": datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
        })
    return archivos
