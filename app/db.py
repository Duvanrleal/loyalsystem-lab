"""Capa de acceso unificada a SQLite local y Turso (libSQL vía HTTP /v2/pipeline).

Permite desarrollar localmente con SQLite sin configuración externa y desplegar en
Vercel conectando a Turso mediante HTTP puro (sin dependencias nativas de Rust/C).
"""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path
from typing import Any, Sequence

import httpx

from app.config import Settings, settings


class DatabaseError(RuntimeError):
    """Error de ejecución en SQLite o Turso."""


def _encode_turso_arg(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii")}
    return {"type": "text", "value": str(value)}


def _decode_turso_cell(cell: dict[str, Any]) -> Any:
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "blob":
        return base64.b64decode(cell.get("base64", ""))
    return cell.get("value")


def _decode_turso_rows(exec_result: dict[str, Any]) -> list[dict[str, Any]]:
    cols = [col.get("name", f"col_{i}") for i, col in enumerate(exec_result.get("cols", []))]
    rows: list[dict[str, Any]] = []
    for raw_row in exec_result.get("rows", []):
        row_dict = {cols[i]: _decode_turso_cell(raw_row[i]) for i in range(len(cols))}
        rows.append(row_dict)
    return rows


class Database:
    """Cliente unificado para SQLite local y Turso HTTP v2 pipeline."""

    def __init__(self, cfg: Settings | None = None, http_client: httpx.Client | None = None) -> None:
        self.cfg = cfg or settings
        self._http_client = http_client

    @property
    def backend_name(self) -> str:
        return "turso" if self.cfg.is_turso else "sqlite"

    def _connect_sqlite(self) -> sqlite3.Connection:
        db_path = Path(self.cfg.local_sqlite_path)
        if str(db_path) != ":memory:":
            db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if str(db_path) != ":memory:":
            try:
                conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError:
                pass
        return conn

    def _turso_pipeline(self, requests_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
        base_url = self.cfg.turso_database_url.rstrip("/")
        if base_url.startswith("libsql://"):
            base_url = base_url.replace("libsql://", "https://", 1)

        pipeline_url = f"{base_url}/v2/pipeline"
        headers = {
            "Authorization": f"Bearer {self.cfg.turso_auth_token}",
            "Content-Type": "application/json",
        }
        payload = {"requests": [*requests_list, {"type": "close"}]}

        try:
            if self._http_client is not None:
                resp = self._http_client.post(pipeline_url, json=payload, headers=headers, timeout=15.0)
            else:
                with httpx.Client(timeout=15.0) as client:
                    resp = client.post(pipeline_url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise DatabaseError(f"Error de red al conectar con Turso: {exc}") from exc

        if resp.status_code != 200:
            raise DatabaseError(f"Error HTTP {resp.status_code} de Turso: {resp.text[:300]}")

        data = resp.json()
        results = data.get("results", [])
        for item in results:
            if item.get("type") == "error":
                err = item.get("error") or {}
                raise DatabaseError(f"Error SQL en Turso: {err.get('message', str(err))}")
        return results

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        """Ejecuta una consulta SELECT y devuelve una lista de diccionarios."""
        if self.cfg.is_turso:
            stmt: dict[str, Any] = {"sql": sql}
            if params:
                stmt["args"] = [_encode_turso_arg(p) for p in params]
            results = self._turso_pipeline([{"type": "execute", "stmt": stmt}])
            exec_res = results[0]["response"]["result"]
            return _decode_turso_rows(exec_res)

        conn = self._connect_sqlite()
        try:
            cur = conn.execute(sql, tuple(params))
            return [dict(row) for row in cur.fetchall()]
        except sqlite3.Error as exc:
            raise DatabaseError(f"Error SQLite en consulta: {exc}") from exc
        finally:
            conn.close()

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        """Ejecuta una consulta SELECT y devuelve el primer registro o None."""
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Ejecuta una sentencia INSERT/UPDATE/DELETE y devuelve las filas afectadas."""
        if self.cfg.is_turso:
            stmt: dict[str, Any] = {"sql": sql}
            if params:
                stmt["args"] = [_encode_turso_arg(p) for p in params]
            results = self._turso_pipeline(
                [
                    {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys = ON"}},
                    {"type": "execute", "stmt": stmt},
                ]
            )
            exec_res = results[1]["response"]["result"]
            return int(exec_res.get("affected_row_count", 0))

        conn = self._connect_sqlite()
        try:
            with conn:
                cur = conn.execute(sql, tuple(params))
                return cur.rowcount
        except sqlite3.Error as exc:
            raise DatabaseError(f"Error SQLite al escribir: {exc}") from exc
        finally:
            conn.close()

    def execute_transaction(self, statements: Sequence[tuple[str, Sequence[Any]]]) -> None:
        """Ejecuta múltiples sentencias SQL de forma atómica (todo o nada)."""
        if not statements:
            return

        if self.cfg.is_turso:
            reqs: list[dict[str, Any]] = [
                {"type": "execute", "stmt": {"sql": "PRAGMA foreign_keys = ON"}},
                {"type": "execute", "stmt": {"sql": "BEGIN"}},
            ]
            for sql, params in statements:
                stmt: dict[str, Any] = {"sql": sql}
                if params:
                    stmt["args"] = [_encode_turso_arg(p) for p in params]
                reqs.append({"type": "execute", "stmt": stmt})
            reqs.append({"type": "execute", "stmt": {"sql": "COMMIT"}})
            self._turso_pipeline(reqs)
            return

        conn = self._connect_sqlite()
        try:
            with conn:
                for sql, params in statements:
                    conn.execute(sql, tuple(params))
        except sqlite3.Error as exc:
            raise DatabaseError(f"Error SQLite en transacción: {exc}") from exc
        finally:
            conn.close()


db = Database()