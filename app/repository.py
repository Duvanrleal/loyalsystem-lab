"""Repositorio de datos y operaciones atómicas de negocio para LoyalSystem."""

from __future__ import annotations

import base64
import csv
import io
import json
from typing import Any

from app.db import Database
from app.domain import (
    ACTIVE_REQUEST_STATUSES,
    CALCULATION_MODES,
    CLIENT_TYPES,
    REQUEST_STATUSES,
    calculate_suggested_points,
    generate_id,
    generate_voucher_code,
    normalize_phone,
    utc_now_iso,
    validate_import_payload,
)
from app.schema import seed_catalog_rewards, seed_catalog_services, seed_demo_records
from app.security import verify_password


class BusinessError(ValueError):
    """Error controlado de validación o regla de negocio."""


class LoyaltyRepository:
    """Capa de acceso y reglas de negocio sobre SQLite / Turso."""

    def __init__(self, database: Database) -> None:
        self.db = database

    # ------------------------------------------------------------------
    # Autenticación de administradores
    # ------------------------------------------------------------------
    def authenticate_admin(self, username: str, password: str) -> dict[str, Any] | None:
        user = self.db.query_one(
            "SELECT id, username, password_hash, full_name FROM admin_users WHERE username = ?",
            (username.strip(),),
        )
        if not user:
            return None
        if not verify_password(password, user["password_hash"]):
            return None
        return {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
        }

    # ------------------------------------------------------------------
    # Configuración y Catálogos (Editables)
    # ------------------------------------------------------------------
    def get_config(self) -> dict[str, Any]:
        row = self.db.query_one("SELECT mode, amount_per_point, updated_at FROM loyalty_config WHERE id = 1")
        if not row:
            return {"mode": "hybrid", "amount_per_point": 1000, "updated_at": utc_now_iso()}
        return row

    def update_config(
        self,
        mode: str,
        amount_per_point: int,
        service_base_points: dict[str, int],
    ) -> None:
        if mode not in CALCULATION_MODES:
            raise BusinessError("Modo de cálculo inválido.")
        if amount_per_point < 100:
            raise BusinessError("La equivalencia por monto debe ser al menos 100 COP por punto.")

        now = utc_now_iso()
        stmts: list[tuple[str, tuple[Any, ...]]] = [
            (
                "UPDATE loyalty_config SET mode = ?, amount_per_point = ?, updated_at = ? WHERE id = 1",
                (mode, int(amount_per_point), now),
            )
        ]
        for svc_id, pts in service_base_points.items():
            stmts.append(
                (
                    "UPDATE services_catalog SET base_points = ? WHERE id = ?",
                    (max(10, int(pts)), svc_id),
                )
            )
        self.db.execute_transaction(stmts)

    def list_services(self, active_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE is_active = 1" if active_only else ""
        rows = self.db.query_all(
            f"SELECT * FROM services_catalog {where} ORDER BY sort_order ASC, name ASC"
        )
        cfg = self.get_config()
        for r in rows:
            try:
                r["highlights"] = json.loads(r.get("highlights_json") or "[]")
            except json.JSONDecodeError:
                r["highlights"] = []
            r["suggested_points"] = calculate_suggested_points(
                r["base_points"], r["suggested_price"], cfg["mode"], cfg["amount_per_point"]
            )
        return rows

    def get_service(self, service_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM services_catalog WHERE id = ?", (service_id,))
        if row:
            try:
                row["highlights"] = json.loads(row.get("highlights_json") or "[]")
            except json.JSONDecodeError:
                row["highlights"] = []
        return row

    def save_service(
        self,
        *,
        service_id: str | None,
        name: str,
        short_name: str,
        description: str,
        base_points: int,
        suggested_price: int,
        highlights: list[str],
        warranty_note: str,
        icon_key: str = "wrench",
        is_active: bool = True,
    ) -> str:
        clean_name = name.strip()
        clean_short = short_name.strip() or clean_name
        if len(clean_name) < 3:
            raise BusinessError("El nombre del servicio debe tener al menos 3 caracteres.")
        if base_points < 10:
            raise BusinessError("Los puntos base deben ser al menos 10.")
        if suggested_price < 0:
            raise BusinessError("El precio sugerido no puede ser negativo.")

        clean_highlights = [h.strip() for h in highlights if h.strip()]
        highlights_json = json.dumps(clean_highlights, ensure_ascii=False)
        safe_icon = icon_key if icon_key in ("wrench", "terminal", "hard-drive", "cpu", "laptop", "key") else "wrench"

        if service_id and self.get_service(service_id):
            self.db.execute(
                """
                UPDATE services_catalog
                SET name = ?, short_name = ?, description = ?, base_points = ?,
                    suggested_price = ?, highlights_json = ?, warranty_note = ?,
                    icon_key = ?, is_active = ?
                WHERE id = ?
                """,
                (
                    clean_name,
                    clean_short,
                    description.strip(),
                    int(base_points),
                    int(suggested_price),
                    highlights_json,
                    warranty_note.strip(),
                    safe_icon,
                    1 if is_active else 0,
                    service_id,
                ),
            )
            return service_id

        new_id = generate_id("svc")
        max_order_row = self.db.query_one("SELECT COALESCE(MAX(sort_order), 0) AS m FROM services_catalog")
        next_order = int((max_order_row or {}).get("m") or 0) + 1
        self.db.execute(
            """
            INSERT INTO services_catalog
            (id, name, short_name, description, base_points, suggested_price,
             highlights_json, warranty_note, icon_key, is_active, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                clean_name,
                clean_short,
                description.strip(),
                int(base_points),
                int(suggested_price),
                highlights_json,
                warranty_note.strip(),
                safe_icon,
                1 if is_active else 0,
                next_order,
            ),
        )
        return new_id

    def list_rewards(self, active_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE is_active = 1" if active_only else ""
        return self.db.query_all(
            f"SELECT * FROM rewards_catalog {where} ORDER BY points_cost ASC, sort_order ASC"
        )

    def get_reward(self, reward_id: str) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM rewards_catalog WHERE id = ?", (reward_id,))

    def save_reward(
        self,
        *,
        reward_id: str | None,
        title: str,
        description: str,
        points_cost: int,
        is_active: bool = True,
    ) -> str:
        clean_title = title.strip()
        if len(clean_title) < 3:
            raise BusinessError("El título de la recompensa debe tener al menos 3 caracteres.")
        if points_cost < 10:
            raise BusinessError("El costo en puntos debe ser al menos 10.")

        if reward_id and self.get_reward(reward_id):
            self.db.execute(
                """
                UPDATE rewards_catalog
                SET title = ?, description = ?, points_cost = ?, is_active = ?
                WHERE id = ?
                """,
                (clean_title, description.strip(), int(points_cost), 1 if is_active else 0, reward_id),
            )
            return reward_id

        new_id = generate_id("rew")
        max_order_row = self.db.query_one("SELECT COALESCE(MAX(sort_order), 0) AS m FROM rewards_catalog")
        next_order = int((max_order_row or {}).get("m") or 0) + 1
        self.db.execute(
            """
            INSERT INTO rewards_catalog (id, title, description, points_cost, is_active, sort_order)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (new_id, clean_title, description.strip(), int(points_cost), 1 if is_active else 0, next_order),
        )
        return new_id

    # ------------------------------------------------------------------
    # Clientes (CRUD + búsqueda exacta para portal + duplicados)
    # ------------------------------------------------------------------
    def list_all_clients_simple(self) -> list[dict[str, Any]]:
        return self.db.query_all(
            "SELECT id, full_name, phone, client_type, points FROM clients ORDER BY full_name ASC"
        )

    def list_clients(
        self,
        *,
        search: str = "",
        client_type: str = "Todos",
        sort: str = "recent",
        page: int = 1,
        per_page: int = 12,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []

        if client_type and client_type != "Todos" and client_type in CLIENT_TYPES:
            clauses.append("client_type = ?")
            params.append(client_type)

        q = search.strip()
        if q:
            like = f"%{q}%"
            phone_q = normalize_phone(q)
            if phone_q:
                clauses.append(
                    "(full_name LIKE ? OR phone LIKE ? OR phone_normalized LIKE ? OR email_or_doc LIKE ? OR notes LIKE ?)"
                )
                params.extend([like, like, f"%{phone_q}%", like, like])
            else:
                clauses.append(
                    "(full_name LIKE ? OR phone LIKE ? OR email_or_doc LIKE ? OR notes LIKE ?)"
                )
                params.extend([like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        order_map = {
            "recent": "last_activity_at DESC",
            "points_desc": "points DESC, full_name ASC",
            "points_asc": "points ASC, full_name ASC",
            "name_asc": "full_name ASC",
        }
        order_sql = order_map.get(sort, "last_activity_at DESC")

        count_row = self.db.query_one(f"SELECT COUNT(*) AS total FROM clients {where_sql}", params)
        total = int((count_row or {}).get("total") or 0)
        safe_page = max(1, page)
        total_pages = max(1, (total + per_page - 1) // per_page)
        if safe_page > total_pages:
            safe_page = total_pages
        offset = (safe_page - 1) * per_page

        items = self.db.query_all(
            f"SELECT * FROM clients {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, per_page, offset],
        )
        return {
            "items": items,
            "total": total,
            "page": safe_page,
            "per_page": per_page,
            "total_pages": total_pages,
        }

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM clients WHERE id = ?", (client_id,))

    def lookup_client_exact(self, query: str) -> dict[str, Any] | None:
        """Búsqueda exacta para el Portal del Cliente (evita filtración por subcadenas)."""
        clean = query.strip()
        if len(clean) < 5:
            return None

        # 1. Coincidencia exacta por teléfono normalizado (mín. 7 dígitos)
        phone_norm = normalize_phone(clean)
        if len(phone_norm) >= 7:
            by_phone = self.db.query_one(
                "SELECT * FROM clients WHERE phone_normalized = ?",
                (phone_norm,),
            )
            if by_phone:
                return by_phone

        # 2. Coincidencia exacta por correo electrónico o documento completo (sin distinguir mayúsculas)
        low = clean.lower()
        candidates = self.db.query_all(
            "SELECT * FROM clients WHERE lower(email_or_doc) = ? OR lower(id) = ?",
            (low, low),
        )
        if candidates:
            return candidates[0]

        # 3. Si email_or_doc contiene partes separadas por '·' (ej. 'NIT ... · correo@empresa.co')
        all_with_doc = self.db.query_all("SELECT * FROM clients WHERE email_or_doc != ''")
        for cli in all_with_doc:
            parts = [p.strip().lower() for p in cli["email_or_doc"].split("·")]
            if low in parts:
                return cli
        return None

    def create_client(
        self,
        *,
        full_name: str,
        phone: str,
        email_or_doc: str = "",
        client_type: str = "Particular",
        notes: str = "",
        initial_points: int = 0,
        created_by: str = "admin",
    ) -> dict[str, Any]:
        clean_name = full_name.strip()
        clean_phone = phone.strip()
        phone_norm = normalize_phone(clean_phone)

        if len(clean_name) < 3:
            raise BusinessError("Ingresa el nombre completo del cliente (mínimo 3 caracteres).")
        if len(phone_norm) < 7:
            raise BusinessError("Ingresa un teléfono o WhatsApp válido (mínimo 7 dígitos).")
        if initial_points < 0:
            raise BusinessError("Los puntos iniciales deben ser mayores o iguales a 0.")

        existing = self.db.query_one(
            "SELECT id, full_name FROM clients WHERE phone_normalized = ?", (phone_norm,)
        )
        if existing:
            raise BusinessError(
                f"Ya existe un cliente registrado con ese teléfono ({existing['full_name']})."
            )

        safe_type = client_type if client_type in CLIENT_TYPES else "Particular"
        pts = int(initial_points)
        now = utc_now_iso()
        new_id = generate_id("cli")

        stmts: list[tuple[str, tuple[Any, ...]]] = [
            (
                """
                INSERT INTO clients
                (id, full_name, phone, phone_normalized, email_or_doc, client_type, notes,
                 points, total_earned, total_redeemed, created_at, last_activity_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    new_id,
                    clean_name,
                    clean_phone,
                    phone_norm,
                    email_or_doc.strip(),
                    safe_type,
                    notes.strip(),
                    pts,
                    pts,
                    now,
                    now,
                ),
            )
        ]

        if pts > 0:
            stmts.append(
                (
                    """
                    INSERT INTO point_transactions
                    (id, client_id, type, points, balance_after, service_id, service_name,
                     reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                    VALUES (?, ?, 'earned', ?, ?, NULL, 'Bono de Bienvenida LoyalSystem',
                            'Puntos iniciales asignados al registrar el cliente', NULL, NULL, NULL, NULL, ?, ?)
                    """,
                    (generate_id("tx"), new_id, pts, pts, created_by, now),
                )
            )

        self.db.execute_transaction(stmts)
        return self.get_client(new_id)  # type: ignore[return-value]

    def update_client(
        self,
        client_id: str,
        *,
        full_name: str,
        phone: str,
        email_or_doc: str,
        client_type: str,
        notes: str,
    ) -> dict[str, Any]:
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("El cliente no existe.")

        clean_name = full_name.strip()
        clean_phone = phone.strip()
        phone_norm = normalize_phone(clean_phone)
        if len(clean_name) < 3:
            raise BusinessError("El nombre debe tener al menos 3 caracteres.")
        if len(phone_norm) < 7:
            raise BusinessError("Ingresa un teléfono o WhatsApp válido.")

        duplicate = self.db.query_one(
            "SELECT id, full_name FROM clients WHERE phone_normalized = ? AND id != ?",
            (phone_norm, client_id),
        )
        if duplicate:
            raise BusinessError(
                f"Otro cliente ({duplicate['full_name']}) ya tiene registrado ese teléfono."
            )

        safe_type = client_type if client_type in CLIENT_TYPES else "Particular"
        self.db.execute(
            """
            UPDATE clients
            SET full_name = ?, phone = ?, phone_normalized = ?, email_or_doc = ?,
                client_type = ?, notes = ?
            WHERE id = ?
            """,
            (
                clean_name,
                clean_phone,
                phone_norm,
                email_or_doc.strip(),
                safe_type,
                notes.strip(),
                client_id,
            ),
        )
        return self.get_client(client_id)  # type: ignore[return-value]

    def delete_client(self, client_id: str) -> dict[str, Any]:
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("El cliente ya no existe.")
        # Limpieza explícita + ON DELETE CASCADE para máxima seguridad en SQLite y Turso
        self.db.execute_transaction(
            [
                ("DELETE FROM service_requests WHERE client_id = ?", (client_id,)),
                ("DELETE FROM point_transactions WHERE client_id = ?", (client_id,)),
                ("DELETE FROM clients WHERE id = ?", (client_id,)),
            ]
        )
        return client

    # ------------------------------------------------------------------
    # Servicios, Acreditación de Puntos, Canjes y Ajustes Auditables
    # ------------------------------------------------------------------
    def record_service(
        self,
        *,
        client_id: str,
        service_id: str,
        amount_cop: int,
        points_to_add: int,
        device_info: str,
        reason: str,
        request_id: str | None = None,
        created_by: str = "admin",
    ) -> dict[str, Any]:
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("Selecciona un cliente válido.")

        service = self.get_service(service_id)
        if not service:
            raise BusinessError("Selecciona una línea de servicio válida.")

        pts = int(points_to_add)
        if pts <= 0:
            raise BusinessError("La cantidad de puntos a sumar debe ser mayor a 0.")

        clean_reason = reason.strip()
        if len(clean_reason) < 3:
            raise BusinessError("Describe brevemente el trabajo realizado (mínimo 3 caracteres).")

        safe_amount = int(amount_cop) if amount_cop and int(amount_cop) > 0 else None
        now = utc_now_iso()
        new_balance = int(client["points"]) + pts
        tx_id = generate_id("tx")

        stmts: list[tuple[str, tuple[Any, ...]]] = [
            (
                """
                UPDATE clients
                SET points = points + ?, total_earned = total_earned + ?, last_activity_at = ?
                WHERE id = ?
                """,
                (pts, pts, now, client_id),
            ),
            (
                """
                INSERT INTO point_transactions
                (id, client_id, type, points, balance_after, service_id, service_name,
                 reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                VALUES (?, ?, 'earned', ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (
                    tx_id,
                    client_id,
                    pts,
                    new_balance,
                    service["id"],
                    service["name"],
                    clean_reason,
                    safe_amount,
                    device_info.strip() or None,
                    created_by,
                    now,
                ),
            ),
        ]

        # Solo marcar como Completado si la solicitud realmente pertenece al cliente atendido
        if request_id:
            stmts.append(
                (
                    "UPDATE service_requests SET status = 'Completado', updated_at = ? WHERE id = ? AND client_id = ?",
                    (now, request_id, client_id),
                )
            )

        self.db.execute_transaction(stmts)
        return {
            "tx_id": tx_id,
            "client_name": client["full_name"],
            "service_name": service["name"],
            "points_added": pts,
            "new_balance": new_balance,
        }

    def redeem_points(
        self,
        *,
        client_id: str,
        points_to_redeem: int,
        reward_title: str,
        reason: str,
        from_portal: bool = False,
        created_by: str = "admin",
    ) -> dict[str, Any]:
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("Selecciona un cliente válido.")

        pts = int(points_to_redeem)
        if pts <= 0:
            raise BusinessError("Los puntos a canjear deben ser mayores a 0.")
        if pts > int(client["points"]):
            raise BusinessError(
                f"Saldo insuficiente: {client['full_name']} dispone de {client['points']} pts."
            )

        clean_reason = reason.strip()
        if len(clean_reason) < 3:
            raise BusinessError("Especifica el motivo o beneficio del canje.")

        now = utc_now_iso()
        new_balance = int(client["points"]) - pts
        tx_id = generate_id("tx")
        voucher_code = generate_voucher_code()
        voucher_status = "Pendiente" if from_portal else "Entregado"

        self.db.execute_transaction(
            [
                (
                    """
                    UPDATE clients
                    SET points = points - ?, total_redeemed = total_redeemed + ?, last_activity_at = ?
                    WHERE id = ? AND points >= ?
                    """,
                    (pts, pts, now, client_id, pts),
                ),
                (
                    """
                    INSERT INTO point_transactions
                    (id, client_id, type, points, balance_after, service_id, service_name,
                     reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                    VALUES (?, ?, 'redeemed', ?, ?, NULL, ?, ?, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        tx_id,
                        client_id,
                        pts,
                        new_balance,
                        reward_title.strip() or "Canje de Puntos LoyalSystem",
                        clean_reason,
                        voucher_code,
                        voucher_status,
                        created_by,
                        now,
                    ),
                ),
            ]
        )
        return {
            "tx_id": tx_id,
            "client_name": client["full_name"],
            "points_redeemed": pts,
            "new_balance": new_balance,
            "voucher_code": voucher_code,
            "voucher_status": voucher_status,
        }

    def adjust_points(
        self,
        *,
        client_id: str,
        delta: int,
        reason: str,
        created_by: str = "admin",
    ) -> dict[str, Any]:
        """Ajuste o reversión manual auditable (positivo o negativo)."""
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("Cliente no encontrado.")

        diff = int(delta)
        if diff == 0:
            raise BusinessError("El ajuste de puntos debe ser distinto de 0.")
        clean_reason = reason.strip()
        if len(clean_reason) < 5:
            raise BusinessError("Debes ingresar un motivo auditable (mínimo 5 caracteres).")

        new_balance = int(client["points"]) + diff
        if new_balance < 0:
            raise BusinessError(
                f"El ajuste dejaría el saldo negativo (saldo actual: {client['points']} pts)."
            )

        now = utc_now_iso()
        earned_delta = diff if diff > 0 else 0
        redeemed_delta = abs(diff) if diff < 0 else 0
        label = "Ajuste de Puntos (+)" if diff > 0 else "Reversión / Ajuste de Puntos (-)"

        self.db.execute_transaction(
            [
                (
                    """
                    UPDATE clients
                    SET points = ?, total_earned = total_earned + ?, total_redeemed = total_redeemed + ?,
                        last_activity_at = ?
                    WHERE id = ?
                    """,
                    (new_balance, earned_delta, redeemed_delta, now, client_id),
                ),
                (
                    """
                    INSERT INTO point_transactions
                    (id, client_id, type, points, balance_after, service_id, service_name,
                     reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                    VALUES (?, ?, 'adjustment', ?, ?, NULL, ?, ?, NULL, NULL, NULL, NULL, ?, ?)
                    """,
                    (
                        generate_id("tx"),
                        client_id,
                        diff,
                        new_balance,
                        label,
                        clean_reason,
                        created_by,
                        now,
                    ),
                ),
            ]
        )
        return {
            "client_name": client["full_name"],
            "delta": diff,
            "new_balance": new_balance,
        }

    def mark_voucher_delivered(self, tx_id: str) -> dict[str, Any]:
        tx = self.db.query_one(
            """
            SELECT t.*, c.full_name AS client_name
            FROM point_transactions t
            JOIN clients c ON c.id = t.client_id
            WHERE t.id = ? AND t.voucher_code IS NOT NULL
            """,
            (tx_id,),
        )
        if not tx:
            raise BusinessError("No se encontró el comprobante de canje.")
        self.db.execute(
            "UPDATE point_transactions SET voucher_status = 'Entregado' WHERE id = ?",
            (tx_id,),
        )
        return tx

    # ------------------------------------------------------------------
    # Solicitudes desde el Portal del Cliente
    # ------------------------------------------------------------------
    def create_service_request(
        self,
        *,
        client_id: str,
        service_id: str,
        device_info: str,
        notes: str,
    ) -> dict[str, Any]:
        client = self.get_client(client_id)
        if not client:
            raise BusinessError("Cliente no encontrado.")
        service = self.get_service(service_id)
        if not service:
            raise BusinessError("Servicio no válido.")
        clean_notes = notes.strip()
        if len(clean_notes) < 3:
            raise BusinessError("Cuéntanos brevemente qué necesita tu equipo.")

        now = utc_now_iso()
        req_id = generate_id("req")
        self.db.execute(
            """
            INSERT INTO service_requests
            (id, client_id, service_id, service_name, device_info, notes, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Pendiente', ?, ?)
            """,
            (
                req_id,
                client_id,
                service["id"],
                service["name"],
                device_info.strip(),
                clean_notes,
                now,
                now,
            ),
        )
        return self.db.query_one("SELECT * FROM service_requests WHERE id = ?", (req_id,))  # type: ignore[return-value]

    def update_request_status(self, request_id: str, new_status: str) -> dict[str, Any]:
        if new_status not in REQUEST_STATUSES:
            raise BusinessError("Estado de solicitud inválido.")
        req = self.db.query_one("SELECT * FROM service_requests WHERE id = ?", (request_id,))
        if not req:
            raise BusinessError("Solicitud no encontrada.")
        self.db.execute(
            "UPDATE service_requests SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, utc_now_iso(), request_id),
        )
        return req

    def list_active_requests(self) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in ACTIVE_REQUEST_STATUSES)
        return self.db.query_all(
            f"""
            SELECT r.*, c.full_name AS client_name, c.phone AS client_phone
            FROM service_requests r
            JOIN clients c ON c.id = r.client_id
            WHERE r.status IN ({placeholders})
            ORDER BY r.created_at DESC
            """,
            ACTIVE_REQUEST_STATUSES,
        )

    def list_client_requests(self, client_id: str) -> list[dict[str, Any]]:
        return self.db.query_all(
            "SELECT * FROM service_requests WHERE client_id = ? ORDER BY created_at DESC",
            (client_id,),
        )

    def list_pending_vouchers(self) -> list[dict[str, Any]]:
        return self.db.query_all(
            """
            SELECT t.*, c.full_name AS client_name, c.phone AS client_phone
            FROM point_transactions t
            JOIN clients c ON c.id = t.client_id
            WHERE t.voucher_status = 'Pendiente'
            ORDER BY t.created_at DESC
            """
        )

    # ------------------------------------------------------------------
    # Transacciones, Métricas y Reportes
    # ------------------------------------------------------------------
    def get_dashboard_metrics(self) -> dict[str, Any]:
        cli_row = self.db.query_one(
            "SELECT COUNT(*) AS total_clients, COALESCE(SUM(points), 0) AS total_points_active FROM clients"
        ) or {}
        tx_row = self.db.query_one(
            """
            SELECT
                SUM(CASE WHEN type = 'earned' THEN 1 ELSE 0 END) AS total_services_count,
                SUM(CASE WHEN type = 'redeemed' THEN 1 ELSE 0 END) AS total_redemptions_count,
                COALESCE(SUM(CASE WHEN type = 'redeemed' THEN points ELSE 0 END), 0) AS total_redeemed_points,
                COALESCE(SUM(CASE WHEN type = 'earned' AND amount_cop IS NOT NULL THEN amount_cop ELSE 0 END), 0) AS total_revenue_cop
            FROM point_transactions
            """
        ) or {}
        return {
            "total_clients": int(cli_row.get("total_clients") or 0),
            "total_points_active": int(cli_row.get("total_points_active") or 0),
            "total_services_count": int(tx_row.get("total_services_count") or 0),
            "total_redemptions_count": int(tx_row.get("total_redemptions_count") or 0),
            "total_redeemed_points": int(tx_row.get("total_redeemed_points") or 0),
            "total_revenue_cop": int(tx_row.get("total_revenue_cop") or 0),
        }

    def list_top_clients(self, limit: int = 5) -> list[dict[str, Any]]:
        return self.db.query_all(
            "SELECT * FROM clients ORDER BY points DESC, last_activity_at DESC LIMIT ?",
            (limit,),
        )

    def list_recent_transactions(self, limit: int = 6) -> list[dict[str, Any]]:
        return self.db.query_all(
            """
            SELECT t.*, c.full_name AS client_name
            FROM point_transactions t
            LEFT JOIN clients c ON c.id = t.client_id
            ORDER BY t.created_at DESC
            LIMIT ?
            """,
            (limit,),
        )

    def list_client_transactions(self, client_id: str) -> list[dict[str, Any]]:
        return self.db.query_all(
            "SELECT * FROM point_transactions WHERE client_id = ? ORDER BY created_at DESC",
            (client_id,),
        )

    def list_transactions_paginated(
        self,
        *,
        search: str = "",
        tx_type: str = "all",
        page: int = 1,
        per_page: int = 15,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []

        if tx_type in ("earned", "redeemed", "adjustment"):
            clauses.append("t.type = ?")
            params.append(tx_type)

        q = search.strip()
        if q:
            like = f"%{q}%"
            clauses.append(
                "(t.service_name LIKE ? OR t.reason LIKE ? OR COALESCE(t.device_info, '') LIKE ? OR COALESCE(t.voucher_code, '') LIKE ? OR COALESCE(c.full_name, '') LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_row = self.db.query_one(
            f"""
            SELECT COUNT(*) AS total
            FROM point_transactions t
            LEFT JOIN clients c ON c.id = t.client_id
            {where_sql}
            """,
            params,
        )
        total = int((count_row or {}).get("total") or 0)
        total_pages = max(1, (total + per_page - 1) // per_page)
        safe_page = min(max(1, page), total_pages)
        offset = (safe_page - 1) * per_page

        items = self.db.query_all(
            f"""
            SELECT t.*, c.full_name AS client_name
            FROM point_transactions t
            LEFT JOIN clients c ON c.id = t.client_id
            {where_sql}
            ORDER BY t.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, per_page, offset],
        )
        return {
            "items": items,
            "total": total,
            "page": safe_page,
            "per_page": per_page,
            "total_pages": total_pages,
        }

    # ------------------------------------------------------------------
    # Respaldo JSON, Exportación CSV y Restauración
    # ------------------------------------------------------------------
    def export_json_payload(self) -> dict[str, Any]:
        cfg = self.get_config()
        services = self.list_services()
        rewards = self.list_rewards()
        clients = self.db.query_all("SELECT * FROM clients ORDER BY created_at DESC")
        transactions = self.db.query_all("SELECT * FROM point_transactions ORDER BY created_at DESC")
        requests_list = self.db.query_all("SELECT * FROM service_requests ORDER BY created_at DESC")

        return {
            "version": "2.0.0",
            "brand": "LoyalSystem",
            "exportedAt": utc_now_iso(),
            "config": {
                "mode": cfg["mode"],
                "amountPerPoint": cfg["amount_per_point"],
                "serviceBasePoints": {s["id"]: s["base_points"] for s in services},
            },
            "services": [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "shortName": s["short_name"],
                    "description": s["description"],
                    "basePoints": s["base_points"],
                    "suggestedPrice": s["suggested_price"],
                    "highlights": s["highlights"],
                    "warrantyNote": s["warranty_note"],
                    "iconKey": s["icon_key"],
                    "isActive": bool(s["is_active"]),
                }
                for s in services
            ],
            "rewards": [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "description": r["description"],
                    "pointsCost": r["points_cost"],
                    "isActive": bool(r["is_active"]),
                }
                for r in rewards
            ],
            "clients": [
                {
                    "id": c["id"],
                    "fullName": c["full_name"],
                    "phone": c["phone"],
                    "emailOrDoc": c["email_or_doc"],
                    "clientType": c["client_type"],
                    "notes": c["notes"],
                    "points": c["points"],
                    "totalEarned": c["total_earned"],
                    "totalRedeemed": c["total_redeemed"],
                    "createdAt": c["created_at"],
                    "lastActivityAt": c["last_activity_at"],
                }
                for c in clients
            ],
            "transactions": [
                {
                    "id": t["id"],
                    "clientId": t["client_id"],
                    "type": t["type"],
                    "points": t["points"],
                    "balanceAfter": t["balance_after"],
                    "serviceId": t["service_id"],
                    "serviceName": t["service_name"],
                    "reason": t["reason"],
                    "amountCOP": t["amount_cop"],
                    "deviceInfo": t["device_info"],
                    "voucherCode": t["voucher_code"],
                    "voucherStatus": t["voucher_status"],
                    "createdBy": t["created_by"],
                    "createdAt": t["created_at"],
                }
                for t in transactions
            ],
            "serviceRequests": [
                {
                    "id": r["id"],
                    "clientId": r["client_id"],
                    "serviceId": r["service_id"],
                    "serviceName": r["service_name"],
                    "deviceInfo": r["device_info"],
                    "notes": r["notes"],
                    "status": r["status"],
                    "createdAt": r["created_at"],
                    "updatedAt": r["updated_at"],
                }
                for r in requests_list
            ],
        }

    def export_transactions_csv(self) -> str:
        """Genera un CSV con BOM UTF-8 compatible con Microsoft Excel."""
        rows = self.db.query_all(
            """
            SELECT t.created_at, COALESCE(c.full_name, 'Cliente eliminado') AS client_name,
                   COALESCE(c.phone, '') AS client_phone, t.type, t.service_name, t.reason,
                   COALESCE(t.device_info, '') AS device_info, t.amount_cop, t.points,
                   t.balance_after, COALESCE(t.voucher_code, '') AS voucher_code,
                   COALESCE(t.voucher_status, '') AS voucher_status, t.created_by
            FROM point_transactions t
            LEFT JOIN clients c ON c.id = t.client_id
            ORDER BY t.created_at DESC
            """
        )
        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM para Excel en español
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Fecha (UTC)",
                "Cliente",
                "Teléfono",
                "Tipo",
                "Servicio / Concepto",
                "Detalle / Motivo",
                "Equipo",
                "Valor COP",
                "Puntos",
                "Saldo Final",
                "Código Canje",
                "Estado Canje",
                "Registrado Por",
            ]
        )
        for r in rows:
            signed_pts = -abs(r["points"]) if r["type"] == "redeemed" else r["points"]
            writer.writerow(
                [
                    r["created_at"],
                    r["client_name"],
                    r["client_phone"],
                    r["type"],
                    r["service_name"],
                    r["reason"],
                    r["device_info"],
                    r["amount_cop"] if r["amount_cop"] is not None else "",
                    signed_pts,
                    r["balance_after"],
                    r["voucher_code"],
                    r["voucher_status"],
                    r["created_by"],
                ]
            )
        return buf.getvalue()

    def import_json_payload(self, raw_text: str) -> dict[str, int]:
        validated = validate_import_payload(raw_text)
        now = utc_now_iso()
        stmts: list[tuple[str, tuple[Any, ...]]] = [
            ("DELETE FROM service_requests", ()),
            ("DELETE FROM point_transactions", ()),
            ("DELETE FROM clients", ()),
            (
                "UPDATE loyalty_config SET mode = ?, amount_per_point = ?, updated_at = ? WHERE id = 1",
                (
                    validated["config"]["mode"],
                    validated["config"]["amount_per_point"],
                    now,
                ),
            ),
        ]

        for svc_id, pts in validated["config"]["service_base_points"].items():
            stmts.append(
                ("UPDATE services_catalog SET base_points = ? WHERE id = ?", (pts, svc_id))
            )

        for c in validated["clients"]:
            stmts.append(
                (
                    """
                    INSERT INTO clients
                    (id, full_name, phone, phone_normalized, email_or_doc, client_type, notes,
                     points, total_earned, total_redeemed, created_at, last_activity_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        c["id"],
                        c["full_name"],
                        c["phone"],
                        c["phone_normalized"],
                        c["email_or_doc"],
                        c["client_type"],
                        c["notes"],
                        c["points"],
                        c["total_earned"],
                        c["total_redeemed"],
                        c["created_at"],
                        c["last_activity_at"],
                    ),
                )
            )

        for t in validated["transactions"]:
            stmts.append(
                (
                    """
                    INSERT INTO point_transactions
                    (id, client_id, type, points, balance_after, service_id, service_name,
                     reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t["id"],
                        t["client_id"],
                        t["type"],
                        t["points"],
                        t["balance_after"],
                        t["service_id"],
                        t["service_name"],
                        t["reason"],
                        t["amount_cop"],
                        t["device_info"],
                        t["voucher_code"],
                        t["voucher_status"],
                        t["created_by"],
                        t["created_at"],
                    ),
                )
            )

        for r in validated["service_requests"]:
            stmts.append(
                (
                    """
                    INSERT INTO service_requests
                    (id, client_id, service_id, service_name, device_info, notes, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["id"],
                        r["client_id"],
                        r["service_id"],
                        r["service_name"],
                        r["device_info"],
                        r["notes"],
                        r["status"],
                        r["created_at"],
                        r["updated_at"],
                    ),
                )
            )

        self.db.execute_transaction(stmts)
        return {
            "clients": len(validated["clients"]),
            "transactions": len(validated["transactions"]),
            "requests": len(validated["service_requests"]),
        }

    def reset_seed_data(self) -> None:
        now = utc_now_iso()
        self.db.execute_transaction(
            [
                ("DELETE FROM service_requests", ()),
                ("DELETE FROM point_transactions", ()),
                ("DELETE FROM clients", ()),
                ("UPDATE loyalty_config SET mode = 'hybrid', amount_per_point = 1000, updated_at = ? WHERE id = 1", (now,)),
            ]
        )
        seed_catalog_services(self.db)
        seed_catalog_rewards(self.db)
        seed_demo_records(self.db)

    # ------------------------------------------------------------------
    # Configuración de WhatsApp, Redes Sociales y Alertas
    # ------------------------------------------------------------------
    @staticmethod
    def _sanitize_url(raw_url: str) -> str:
        val = (raw_url or "").strip()
        if not val:
            return ""
        if val.startswith(("http://", "https://", "/")):
            return val
        return f"https://{val}"

    def get_site_settings(self) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM site_settings WHERE id = 1")
        if row:
            return row
        return {
            "id": 1,
            "lab_whatsapp": "+57 300 000 0000",
            "whatsapp_webhook_url": "",
            "instagram_url": "",
            "facebook_url": "",
            "tiktok_url": "",
            "youtube_url": "",
            "address_text": "Laboratorio Técnico LoyalSystem",
            "schedule_text": "Lunes a Sábado · 9:00 a.m. – 6:00 p.m.",
            "updated_at": utc_now_iso(),
        }

    def update_site_settings(
        self,
        *,
        lab_whatsapp: str,
        whatsapp_webhook_url: str = "",
        instagram_url: str = "",
        facebook_url: str = "",
        tiktok_url: str = "",
        youtube_url: str = "",
        address_text: str = "",
        schedule_text: str = "",
    ) -> dict[str, Any]:
        clean_wa = lab_whatsapp.strip()
        if len(normalize_phone(clean_wa)) < 7:
            raise BusinessError("Ingresa un número de WhatsApp válido para el laboratorio.")

        clean_webhook = (whatsapp_webhook_url or "").strip()
        if clean_webhook and not clean_webhook.startswith(("http://", "https://")):
            raise BusinessError("La URL del webhook debe empezar por https:// o http://.")

        now = utc_now_iso()
        self.db.execute(
            """
            UPDATE site_settings
            SET lab_whatsapp = ?, whatsapp_webhook_url = ?, instagram_url = ?,
                facebook_url = ?, tiktok_url = ?, youtube_url = ?,
                address_text = ?, schedule_text = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                clean_wa,
                clean_webhook,
                self._sanitize_url(instagram_url),
                self._sanitize_url(facebook_url),
                self._sanitize_url(tiktok_url),
                self._sanitize_url(youtube_url),
                address_text.strip(),
                schedule_text.strip(),
                now,
            ),
        )
        return self.get_site_settings()

    def get_admin_alerts_summary(self) -> dict[str, Any]:
        req_row = self.db.query_one(
            "SELECT COUNT(*) AS cnt FROM service_requests WHERE status = 'Pendiente'"
        ) or {}
        voucher_row = self.db.query_one(
            "SELECT COUNT(*) AS cnt FROM point_transactions WHERE voucher_status = 'Pendiente'"
        ) or {}
        latest = self.db.query_one(
            """
            SELECT r.id, r.service_name, r.device_info, r.created_at, c.full_name AS client_name
            FROM service_requests r
            JOIN clients c ON c.id = r.client_id
            WHERE r.status = 'Pendiente'
            ORDER BY r.created_at DESC
            LIMIT 1
            """
        )
        pending_req = int(req_row.get("cnt") or 0)
        pending_vouchers = int(voucher_row.get("cnt") or 0)
        return {
            "pending_requests_count": pending_req,
            "pending_vouchers_count": pending_vouchers,
            "total_alerts": pending_req + pending_vouchers,
            "latest_request": latest,
        }

    # ------------------------------------------------------------------
    # Productos en venta y Ventana Emergente (Popup)
    # ------------------------------------------------------------------
    def list_products(self, active_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE is_active = 1" if active_only else ""
        return self.db.query_all(
            f"SELECT * FROM promo_products {where} ORDER BY is_featured_popup DESC, created_at DESC"
        )

    def get_featured_popup_product(self) -> dict[str, Any] | None:
        return self.db.query_one(
            """
            SELECT * FROM promo_products
            WHERE is_active = 1 AND is_featured_popup = 1
            ORDER BY created_at DESC
            LIMIT 1
            """
        )

    def get_product(self, product_id: str) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM promo_products WHERE id = ?", (product_id,))

    def save_product(
        self,
        *,
        product_id: str | None,
        title: str,
        badge_text: str,
        description: str,
        specs: str,
        price_cop: int,
        points_bonus: int,
        image_url: str = "",
        is_featured_popup: bool = False,
        is_active: bool = True,
    ) -> str:
        clean_title = title.strip()
        if len(clean_title) < 3:
            raise BusinessError("El nombre del producto debe tener al menos 3 caracteres.")
        if price_cop < 0:
            raise BusinessError("El precio del producto no puede ser negativo.")
        if points_bonus < 0:
            raise BusinessError("Los puntos de bono no pueden ser negativos.")

        clean_img = (image_url or "").strip()
        if clean_img and not clean_img.startswith(("http://", "https://", "/")):
            raise BusinessError("La URL de imagen debe iniciar con https:// o /static/...")

        clean_badge = badge_text.strip() or "EQUIPO EN VENTA"
        featured_int = 1 if (is_featured_popup and is_active) else 0
        active_int = 1 if is_active else 0

        stmts: list[tuple[str, tuple[Any, ...]]] = []
        if featured_int == 1:
            stmts.append(("UPDATE promo_products SET is_featured_popup = 0", ()))

        if product_id and self.get_product(product_id):
            stmts.append(
                (
                    """
                    UPDATE promo_products
                    SET title = ?, badge_text = ?, description = ?, specs = ?,
                        price_cop = ?, points_bonus = ?, image_url = ?,
                        is_featured_popup = ?, is_active = ?
                    WHERE id = ?
                    """,
                    (
                        clean_title,
                        clean_badge,
                        description.strip(),
                        specs.strip(),
                        int(price_cop),
                        int(points_bonus),
                        clean_img,
                        featured_int,
                        active_int,
                        product_id,
                    ),
                )
            )
            self.db.execute_transaction(stmts)
            return product_id

        new_id = generate_id("prod")
        stmts.append(
            (
                """
                INSERT INTO promo_products
                (id, title, badge_text, description, specs, price_cop, points_bonus,
                 image_url, is_featured_popup, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    clean_title,
                    clean_badge,
                    description.strip(),
                    specs.strip(),
                    int(price_cop),
                    int(points_bonus),
                    clean_img,
                    featured_int,
                    active_int,
                    utc_now_iso(),
                ),
            )
        )
        self.db.execute_transaction(stmts)
        return new_id

    def delete_product(self, product_id: str) -> dict[str, Any]:
        prod = self.get_product(product_id)
        if not prod:
            raise BusinessError("El producto no existe.")
        self.db.execute_transaction(
            [
                ("DELETE FROM product_images WHERE product_id = ?", (product_id,)),
                ("DELETE FROM promo_products WHERE id = ?", (product_id,)),
            ]
        )
        return prod

    def save_product_image(self, product_id: str, content_type: str, raw_bytes: bytes) -> str:
        """Guarda la imagen en base de datos (SQLite / Turso) y actualiza image_url."""
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        now = utc_now_iso()
        version_tag = str(abs(hash(now)) % 1_000_000)
        media_url = f"/media/products/{product_id}?v={version_tag}"
        self.db.execute_transaction(
            [
                (
                    """
                    INSERT OR REPLACE INTO product_images (product_id, content_type, data_base64, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (product_id, content_type, encoded, now),
                ),
                (
                    "UPDATE promo_products SET image_url = ? WHERE id = ?",
                    (media_url, product_id),
                ),
            ]
        )
        return media_url

    def get_product_image(self, product_id: str) -> tuple[str, bytes] | None:
        """Devuelve (content_type, raw_bytes) de una imagen subida desde el panel admin."""
        row = self.db.query_one(
            "SELECT content_type, data_base64 FROM product_images WHERE product_id = ?",
            (product_id,),
        )
        if not row:
            return None
        try:
            return str(row["content_type"]), base64.b64decode(row["data_base64"])
        except Exception:
            return None
