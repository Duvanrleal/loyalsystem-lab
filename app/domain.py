"""Lógica de dominio pura: cálculo de puntos, normalización, formato y validación."""

from __future__ import annotations

import json
import math
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

CLIENT_TYPES: tuple[str, ...] = ("Particular", "Empresa", "Estudiante", "Gamer / Pro")
CALCULATION_MODES: tuple[str, ...] = ("hybrid", "fixed", "amount")
REQUEST_STATUSES: tuple[str, ...] = (
    "Pendiente",
    "En diagnóstico",
    "En proceso",
    "Listo para entrega",
    "Completado",
    "Cancelado",
)
ACTIVE_REQUEST_STATUSES: tuple[str, ...] = (
    "Pendiente",
    "En diagnóstico",
    "En proceso",
    "Listo para entrega",
)

MONTHS_ES = [
    "ene",
    "feb",
    "mar",
    "abr",
    "may",
    "jun",
    "jul",
    "ago",
    "sep",
    "oct",
    "nov",
    "dic",
]


def utc_now_iso() -> str:
    """Devuelve la fecha/hora actual en formato ISO 8601 UTC."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def generate_id(prefix: str) -> str:
    """Genera un identificador legible único."""
    ts = format(int(time.time() * 1000), "x")
    rand = secrets.token_hex(3)
    return f"{prefix}_{ts}_{rand}"


def generate_voucher_code() -> str:
    """Genera un código corto verificable en mostrador para canjes del portal."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    token = "".join(secrets.choice(alphabet) for _ in range(6))
    return f"LS-{token}"


def normalize_phone(raw_phone: str) -> str:
    """Extrae únicamente los dígitos del teléfono para búsquedas y control de duplicados."""
    digits = re.sub(r"\D+", "", raw_phone or "")
    # Normalizar números colombianos con prefijo 57 para evitar duplicados (+57 314... vs 314...)
    if len(digits) == 12 and digits.startswith("57"):
        return digits[2:]
    return digits


def build_whatsapp_url(phone: str, message: str = "") -> str:
    """Construye un enlace directo a WhatsApp (wa.me) con prefijo +57 por defecto."""
    digits = re.sub(r"\D+", "", phone or "")
    if not digits:
        return ""
    if len(digits) == 10 and digits.startswith("3"):
        digits = "57" + digits
    base = f"https://wa.me/{digits}"
    if message:
        return f"{base}?text={quote(message)}"
    return base


def build_status_whatsapp_message(
    client_name: str,
    service_name: str,
    device_info: str,
    status: str,
) -> str:
    """Construye un mensaje personalizado de WhatsApp al cambiar el estado de una solicitud."""
    device_part = f" ({device_info})" if (device_info or "").strip() else ""
    if status == "En diagnóstico":
        return (
            f"Hola {client_name}, te informamos desde LoyalSystem que tu equipo{device_part} "
            f"para «{service_name}» ya se encuentra *En diagnóstico*. Te avisaremos apenas tengamos el informe técnico."
        )
    if status == "En proceso":
        return (
            f"Hola {client_name}, tu servicio de «{service_name}»{device_part} en LoyalSystem "
            f"ya está *En proceso* técnico."
        )
    if status == "Listo para entrega":
        return (
            f"Hola {client_name}, ¡buenas noticias! Tu equipo{device_part} ({service_name}) "
            f"en LoyalSystem ya está *Listo para entrega*. Puedes pasar a recogerlo en nuestro horario de atención."
        )
    if status == "Completado":
        return (
            f"Hola {client_name}, tu servicio de «{service_name}»{device_part} en LoyalSystem "
            f"fue marcado como *Completado*. ¡Gracias por confiar en nosotros! Ya puedes consultar tus puntos en el portal."
        )
    if status == "Cancelado":
        return (
            f"Hola {client_name}, tu solicitud de «{service_name}»{device_part} en LoyalSystem "
            f"fue marcada como *Cancelada*. Si deseas reprogramarla, escríbenos por aquí."
        )
    return (
        f"Hola {client_name}, tu solicitud de «{service_name}»{device_part} en LoyalSystem "
        f"se encuentra en estado *{status}*. Pronto iniciaremos la atención."
    )


def calculate_suggested_points(
    base_points: int,
    amount_cop: int,
    mode: str,
    amount_per_point: int,
) -> int:
    """Calcula los puntos sugeridos según la regla activa del laboratorio."""
    safe_base = max(0, int(base_points))
    safe_amount = max(0, int(amount_cop))
    safe_ratio = max(1, int(amount_per_point))

    amount_points = math.floor(safe_amount / safe_ratio) if safe_amount > 0 else 0

    if mode == "fixed":
        return safe_base
    if mode == "amount":
        return max(amount_points, 10)
    # hybrid: base del servicio + 50% del bono proporcional al monto
    return safe_base + math.floor(amount_points * 0.5)


def format_number(value: Any) -> str:
    """Formatea enteros con separador de miles estilo es-CO (punto)."""
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return "0"
    return f"{n:,}".replace(",", ".")


def format_currency(value: Any) -> str:
    """Formatea valores en pesos colombianos (COP)."""
    if value is None or value == "":
        return "—"
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return "—"
    return f"$ {format_number(n)}"


def format_date_short(iso_date: str | None) -> str:
    """Formatea fecha ISO a texto legible corto (ej. 24 nov 2026)."""
    if not iso_date:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        return f"{dt.day:02d} {MONTHS_ES[dt.month - 1]} {dt.year}"
    except ValueError:
        return str(iso_date)


def format_datetime(iso_date: str | None) -> str:
    """Formatea fecha y hora ISO para bitácoras (ej. 24 nov 2026, 11:20)."""
    if not iso_date:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
        return f"{dt.day:02d} {MONTHS_ES[dt.month - 1]} {dt.year}, {dt.hour:02d}:{dt.minute:02d}"
    except ValueError:
        return str(iso_date)


def validate_import_payload(raw_text: str) -> dict[str, Any]:
    """Valida y normaliza un respaldo JSON antes de restaurarlo en base de datos.

    Es compatible tanto con respaldos de esta versión Python como con los JSON
    exportados por la versión anterior en localStorage.
    """
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"El archivo no es un JSON válido: {exc.msg}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("El archivo debe contener un objeto JSON en la raíz.")

    raw_clients = parsed.get("clients")
    raw_txs = parsed.get("transactions")
    if not isinstance(raw_clients, list) or not isinstance(raw_txs, list):
        raise ValueError('El respaldo debe incluir las listas "clients" y "transactions".')

    now = utc_now_iso()
    clients: list[dict[str, Any]] = []
    client_ids: set[str] = set()
    seen_phones: set[str] = set()

    for idx, c in enumerate(raw_clients, start=1):
        if not isinstance(c, dict):
            raise ValueError(f"El cliente en la posición {idx} no tiene formato válido.")
        cid = str(c.get("id", "")).strip()
        full_name = str(c.get("fullName") or c.get("full_name") or "").strip()
        phone = str(c.get("phone", "")).strip()
        if not cid or len(full_name) < 2 or len(phone) < 7:
            raise ValueError(
                f"El cliente en la posición {idx} no tiene id, nombre o teléfono válido."
            )
        phone_norm = normalize_phone(phone)
        if not phone_norm:
            raise ValueError(f"El teléfono del cliente {full_name} no contiene dígitos válidos.")
        if phone_norm in seen_phones:
            raise ValueError(f"Teléfono duplicado en el respaldo para {full_name} ({phone}).")
        seen_phones.add(phone_norm)

        raw_type = str(c.get("clientType") or c.get("client_type") or "Particular").strip()
        client_type = raw_type if raw_type in CLIENT_TYPES else "Particular"

        created_at = str(c.get("createdAt") or c.get("created_at") or now)
        last_activity = str(c.get("lastActivityAt") or c.get("last_activity_at") or created_at)

        clients.append(
            {
                "id": cid,
                "full_name": full_name,
                "phone": phone,
                "phone_normalized": phone_norm,
                "email_or_doc": str(c.get("emailOrDoc") or c.get("email_or_doc") or "").strip(),
                "client_type": client_type,
                "notes": str(c.get("notes") or "").strip(),
                "points": max(0, int(c.get("points") or 0)),
                "total_earned": max(0, int(c.get("totalEarned") or c.get("total_earned") or 0)),
                "total_redeemed": max(
                    0, int(c.get("totalRedeemed") or c.get("total_redeemed") or 0)
                ),
                "created_at": created_at,
                "last_activity_at": last_activity,
            }
        )
        client_ids.add(cid)

    transactions: list[dict[str, Any]] = []
    for idx, t in enumerate(raw_txs, start=1):
        if not isinstance(t, dict):
            raise ValueError(f"La transacción en la posición {idx} no tiene formato válido.")
        tid = str(t.get("id", "")).strip()
        cid = str(t.get("clientId") or t.get("client_id") or "").strip()
        tx_type = str(t.get("type", "")).strip()
        if not tid or not cid or tx_type not in ("earned", "redeemed", "adjustment"):
            raise ValueError(f"La transacción en la posición {idx} tiene id, cliente o tipo inválido.")
        if cid not in client_ids:
            continue  # Omitir huérfanos en respaldos legados

        raw_amount = t.get("amountCOP") if "amountCOP" in t else t.get("amount_cop")
        amount_cop = int(raw_amount) if isinstance(raw_amount, (int, float)) and raw_amount > 0 else None

        voucher_code = t.get("voucherCode") or t.get("voucher_code")
        voucher_status = t.get("voucherStatus") or t.get("voucher_status")
        if voucher_status not in (None, "Pendiente", "Entregado"):
            voucher_status = None

        transactions.append(
            {
                "id": tid,
                "client_id": cid,
                "type": tx_type,
                "points": int(t.get("points") or 0),
                "balance_after": max(0, int(t.get("balanceAfter") or t.get("balance_after") or 0)),
                "service_id": (t.get("serviceId") or t.get("service_id")) or None,
                "service_name": str(
                    t.get("serviceName") or t.get("service_name") or "Servicio Técnico"
                ).strip(),
                "reason": str(t.get("reason") or "").strip(),
                "amount_cop": amount_cop,
                "device_info": str(t.get("deviceInfo") or t.get("device_info") or "").strip() or None,
                "voucher_code": str(voucher_code).strip() if voucher_code else None,
                "voucher_status": voucher_status,
                "created_by": str(t.get("createdBy") or t.get("created_by") or "import").strip(),
                "created_at": str(t.get("createdAt") or t.get("created_at") or now),
            }
        )

    raw_requests = parsed.get("serviceRequests") or parsed.get("service_requests") or []
    service_requests: list[dict[str, Any]] = []
    if isinstance(raw_requests, list):
        for r in raw_requests:
            if not isinstance(r, dict):
                continue
            rid = str(r.get("id", "")).strip()
            cid = str(r.get("clientId") or r.get("client_id") or "").strip()
            if not rid or cid not in client_ids:
                continue
            status = str(r.get("status") or "Pendiente").strip()
            if status not in REQUEST_STATUSES:
                status = "Pendiente"
            created_at = str(r.get("createdAt") or r.get("created_at") or now)
            service_requests.append(
                {
                    "id": rid,
                    "client_id": cid,
                    "service_id": str(r.get("serviceId") or r.get("service_id") or "hardware_maintenance"),
                    "service_name": str(
                        r.get("serviceName") or r.get("service_name") or "Servicio Técnico"
                    ).strip(),
                    "device_info": str(r.get("deviceInfo") or r.get("device_info") or "").strip(),
                    "notes": str(r.get("notes") or "").strip(),
                    "status": status,
                    "created_at": created_at,
                    "updated_at": str(r.get("updatedAt") or r.get("updated_at") or created_at),
                }
            )

    raw_config = parsed.get("config") if isinstance(parsed.get("config"), dict) else {}
    mode = str(raw_config.get("mode", "hybrid")).strip()
    if mode not in CALCULATION_MODES:
        mode = "hybrid"
    raw_ratio = raw_config.get("amountPerPoint") or raw_config.get("amount_per_point") or 1000
    amount_per_point = max(100, int(raw_ratio)) if isinstance(raw_ratio, (int, float)) else 1000

    raw_base_points = raw_config.get("serviceBasePoints") or raw_config.get("service_base_points") or {}
    service_base_points: dict[str, int] = {}
    if isinstance(raw_base_points, dict):
        for sid, pts in raw_base_points.items():
            if isinstance(pts, (int, float)) and pts > 0:
                service_base_points[str(sid)] = max(10, int(pts))

    return {
        "clients": clients,
        "transactions": transactions,
        "service_requests": service_requests,
        "config": {
            "mode": mode,
            "amount_per_point": amount_per_point,
            "service_base_points": service_base_points,
        },
        "services": parsed.get("services") if isinstance(parsed.get("services"), list) else None,
        "rewards": parsed.get("rewards") if isinstance(parsed.get("rewards"), list) else None,
    }
