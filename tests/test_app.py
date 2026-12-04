"""Pruebas automatizadas de dominio, seguridad, flujos HTTP y protocolo Turso."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database, DatabaseError, _decode_turso_rows, _encode_turso_arg
from app.domain import calculate_suggested_points, normalize_phone
from app.main import create_app


def make_test_settings(db_path: Path, **overrides) -> Settings:
    defaults = dict(
        turso_database_url="",
        turso_auth_token="",
        local_sqlite_path=str(db_path),
        secret_key="test-secret-key-very-secure",
        admin_username="admin",
        admin_password="secret-password",
        admin_full_name="Laboratorio Test",
        app_env="development",
        show_demo_hints=False,
    )
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.fixture()
def client_and_db(tmp_path: Path):
    cfg = make_test_settings(tmp_path / "test.db")
    database = Database(cfg=cfg)
    application = create_app(database=database, cfg=cfg)
    with TestClient(application) as tc:
        yield tc, database


def login_admin(tc: TestClient) -> None:
    resp = tc.post(
        "/admin/login",
        data={"username": "admin", "password": "secret-password", "next_url": "/admin"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/admin"


# ----------------------------------------------------------------------
# 1. Lógica pura de dominio y consistencia de datos semilla
# ----------------------------------------------------------------------
def test_calculate_suggested_points_modes():
    assert calculate_suggested_points(150, 90000, "fixed", 1000) == 150
    assert calculate_suggested_points(150, 90000, "amount", 1000) == 90
    assert calculate_suggested_points(150, 500, "amount", 1000) == 10  # mínimo 10
    assert calculate_suggested_points(150, 90000, "hybrid", 1000) == 195


def test_normalize_phone_colombia():
    assert normalize_phone("+57 314 582 9041") == "3145829041"
    assert normalize_phone("314-582-9041") == "3145829041"


def test_seed_ledger_is_consistent(client_and_db):
    tc, database = client_and_db
    health = tc.get("/api/health")
    assert health.status_code == 200
    assert health.json()["clients"] == 4

    # Verificar que cli_01 cuadre exactamente en el libro contable (200 - 200 + 420 = 420)
    cli01 = database.query_one("SELECT * FROM clients WHERE id = 'cli_01'")
    txs = database.query_all("SELECT type, points FROM point_transactions WHERE client_id = 'cli_01'")
    earned = sum(t["points"] for t in txs if t["type"] == "earned")
    redeemed = sum(t["points"] for t in txs if t["type"] == "redeemed")
    assert earned == cli01["total_earned"] == 620
    assert redeemed == cli01["total_redeemed"] == 200
    assert earned - redeemed == cli01["points"] == 420


# ----------------------------------------------------------------------
# 2. Seguridad y separación de roles
# ----------------------------------------------------------------------
def test_admin_routes_require_authentication(client_and_db):
    tc, _ = client_and_db
    for path in ("/admin", "/admin/clients", "/admin/catalog", "/admin/backup", "/admin/export/json"):
        resp = tc.get(path, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"].startswith("/admin/login")


def test_portal_exact_lookup_prevents_substring_leak(client_and_db):
    tc, _ = client_and_db
    # Una sola letra o número NO debe autenticar a ningún cliente
    resp_bad = tc.post("/portal/lookup", data={"query": "a"}, follow_redirects=True)
    assert "Tarjeta Digital LoyalSystem" not in resp_bad.text
    assert "Cuenta no encontrada" in resp_bad.text

    # Teléfono completo exacto (con o sin +57) SÍ autentica
    resp_ok = tc.post("/portal/lookup", data={"query": "314 582 9041"}, follow_redirects=True)
    assert "Carlos Andrés Mendoza" in resp_ok.text
    assert "Tarjeta Digital LoyalSystem" in resp_ok.text


# ----------------------------------------------------------------------
# 3. Flujos completos: clientes, duplicados, servicios, canjes, ajustes y borrado
# ----------------------------------------------------------------------
def test_admin_client_crud_duplicate_guard_and_cascade_delete(client_and_db):
    tc, database = client_and_db
    login_admin(tc)

    # Crear cliente nuevo con bono inicial
    resp = tc.post(
        "/admin/clients",
        data={
            "full_name": "Diana Carolina Pérez",
            "phone": "+57 315 999 8877",
            "email_or_doc": "diana@ejemplo.co",
            "client_type": "Particular",
            "notes": "MacBook Air M2",
            "initial_points": "50",
            "return_to": "/admin/clients",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Diana Carolina Pérez" in resp.text

    cli = database.query_one("SELECT * FROM clients WHERE phone_normalized = '3159998877'")
    assert cli is not None
    assert cli["points"] == 50

    # Intentar duplicar el mismo teléfono (sin +57) debe ser rechazado
    dup = tc.post(
        "/admin/clients",
        data={
            "full_name": "Otro Nombre",
            "phone": "3159998877",
            "client_type": "Particular",
            "initial_points": "0",
            "return_to": "/admin/clients",
        },
        follow_redirects=True,
    )
    assert "Ya existe un cliente registrado con ese teléfono" in dup.text

    # Crear solicitud para ese cliente y luego eliminar cliente -> no deben quedar huérfanos
    database.execute(
        """
        INSERT INTO service_requests
        (id, client_id, service_id, service_name, device_info, notes, status, created_at, updated_at)
        VALUES ('req_tmp', ?, 'hardware_maintenance', 'Mantenimiento de Hardware', 'MacBook', 'Revisión', 'Pendiente', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')
        """,
        (cli["id"],),
    )

    del_resp = tc.post(f"/admin/clients/{cli['id']}/delete", follow_redirects=True)
    assert "Cliente eliminado" in del_resp.text
    assert database.query_one("SELECT * FROM clients WHERE id = ?", (cli["id"],)) is None
    assert database.query_all("SELECT * FROM service_requests WHERE client_id = ?", (cli["id"],)) == []
    assert database.query_all("SELECT * FROM point_transactions WHERE client_id = ?", (cli["id"],)) == []


def test_portal_redeem_voucher_and_admin_delivery_and_adjustment(client_and_db):
    tc, database = client_and_db

    # 1. Cliente entra al portal y canjea recompensa de 100 pts (cli_01 tiene 420 pts)
    tc.post("/portal/lookup", data={"query": "3145829041"}, follow_redirects=False)
    redeem_resp = tc.post("/portal/redeem", data={"reward_id": "rew_diag"}, follow_redirects=True)
    assert "Canje confirmado · Código LS-" in redeem_resp.text

    cli01 = database.query_one("SELECT * FROM clients WHERE id = 'cli_01'")
    assert cli01["points"] == 320

    voucher_tx = database.query_one(
        "SELECT * FROM point_transactions WHERE client_id = 'cli_01' AND voucher_status = 'Pendiente'"
    )
    assert voucher_tx is not None
    assert voucher_tx["voucher_code"].startswith("LS-")

    # 2. Admin marca el comprobante como entregado y aplica un ajuste auditable
    login_admin(tc)
    deliver_resp = tc.post(
        f"/admin/vouchers/{voucher_tx['id']}/deliver",
        data={"return_to": "/admin"},
        follow_redirects=True,
    )
    assert "entregado" in deliver_resp.text
    updated_tx = database.query_one("SELECT voucher_status FROM point_transactions WHERE id = ?", (voucher_tx["id"],))
    assert updated_tx["voucher_status"] == "Entregado"

    # 3. Ajuste auditable (-20 pts)
    adj_resp = tc.post(
        "/admin/points/adjust",
        data={"client_id": "cli_01", "delta": "-20", "reason": "Corrección de prueba auditada"},
        follow_redirects=True,
    )
    assert "Ajuste auditable aplicado" in adj_resp.text
    assert database.query_one("SELECT points FROM clients WHERE id = 'cli_01'")["points"] == 300


def test_request_fulfillment_and_catalog_edit_and_backup_exports(client_and_db):
    tc, database = client_and_db
    login_admin(tc)

    # Atender solicitud req_01 de cli_03
    rec_resp = tc.post(
        "/admin/services/record",
        data={
            "client_id": "cli_03",
            "service_id": "hardware_maintenance",
            "amount_cop": "90000",
            "points_to_add": "195",
            "device_info": "HP ProBook 450",
            "reason": "Limpieza preventiva y pasta térmica",
            "request_id": "req_01",
            "return_to": "/admin",
        },
        follow_redirects=True,
    )
    assert "+195 puntos acreditados" in rec_resp.text
    assert database.query_one("SELECT status FROM service_requests WHERE id = 'req_01'")["status"] == "Completado"

    # Editar catálogo (crear nueva recompensa)
    rew_resp = tc.post(
        "/admin/catalog/rewards",
        data={
            "reward_id": "",
            "title": "Limpieza de teclado gratis",
            "description": "Limpieza externa detallada",
            "points_cost": "80",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert "Recompensa creada" in rew_resp.text

    # Exportar JSON y CSV
    json_resp = tc.get("/admin/export/json")
    assert json_resp.status_code == 200
    backup_data = json.loads(json_resp.text)
    assert len(backup_data["clients"]) == 4

    csv_resp = tc.get("/admin/export/csv")
    assert csv_resp.status_code == 200
    assert "Fecha (UTC),Cliente" in csv_resp.text

    # Reimportar el mismo JSON y confirmar integridad
    imp_resp = tc.post(
        "/admin/import/json",
        files={"backup_file": ("backup.json", json_resp.content, "application/json")},
        follow_redirects=True,
    )
    assert "Respaldo restaurado correctamente" in imp_resp.text


# ----------------------------------------------------------------------
# 4. Pruebas del cliente HTTP Turso (libSQL /v2/pipeline) con transporte simulado
# ----------------------------------------------------------------------
def test_turso_http_pipeline_encoding_and_execution():
    assert _encode_turso_arg(None) == {"type": "null"}
    assert _encode_turso_arg(42) == {"type": "integer", "value": "42"}
    assert _encode_turso_arg("hola") == {"type": "text", "value": "hola"}

    captured_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://demo-db.turso.io/v2/pipeline"
        assert request.headers["Authorization"] == "Bearer test-token"
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "type": "ok",
                        "response": {
                            "type": "execute",
                            "result": {
                                "cols": [{"name": "id"}, {"name": "points"}],
                                "rows": [
                                    [
                                        {"type": "text", "value": "cli_01"},
                                        {"type": "integer", "value": "420"},
                                    ]
                                ],
                                "affected_row_count": 0,
                            },
                        },
                    },
                    {"type": "ok", "response": {"type": "close"}},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    mock_http = httpx.Client(transport=transport)
    turso_cfg = Settings(
        turso_database_url="https://demo-db.turso.io",
        turso_auth_token="test-token",
        local_sqlite_path=":memory:",
        secret_key="x",
        admin_username="admin",
        admin_password="pw",
        admin_full_name="Test",
        app_env="production",
        show_demo_hints=False,
    )
    turso_db = Database(cfg=turso_cfg, http_client=mock_http)
    assert turso_db.backend_name == "turso"

    rows = turso_db.query_all("SELECT id, points FROM clients WHERE id = ?", ("cli_01",))
    assert rows == [{"id": "cli_01", "points": 420}]
    assert captured_requests[0]["requests"][0]["stmt"]["args"] == [{"type": "text", "value": "cli_01"}]
    assert captured_requests[0]["requests"][-1] == {"type": "close"}


def test_turso_http_pipeline_error_handling():
    def error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [{"type": "error", "error": {"message": "UNIQUE constraint failed"}}]},
        )

    turso_cfg = Settings(
        turso_database_url="https://demo-db.turso.io",
        turso_auth_token="test-token",
        local_sqlite_path=":memory:",
        secret_key="x",
        admin_username="admin",
        admin_password="pw",
        admin_full_name="Test",
        app_env="production",
        show_demo_hints=False,
    )
    turso_db = Database(cfg=turso_cfg, http_client=httpx.Client(transport=httpx.MockTransport(error_handler)))
    with pytest.raises(DatabaseError, match="UNIQUE constraint failed"):
        turso_db.execute("INSERT INTO clients (id) VALUES (?)", ("dup",))


# ----------------------------------------------------------------------
# 5. Alerta WhatsApp + Redes Sociales + Ventana emergente de producto en venta
# ----------------------------------------------------------------------
def test_service_request_whatsapp_alert_and_admin_alerts_api(client_and_db):
    tc, _ = client_and_db

    # /api/admin/alerts exige autenticación
    assert tc.get("/api/admin/alerts").status_code == 401

    # Admin configura WhatsApp oficial y redes sociales
    login_admin(tc)
    cfg_resp = tc.post(
        "/admin/site-settings",
        data={
            "lab_whatsapp": "+57 311 222 3344",
            "whatsapp_webhook_url": "",
            "instagram_url": "https://instagram.com/loyalsystem_oficial",
            "facebook_url": "https://facebook.com/loyalsystem_oficial",
            "tiktok_url": "https://tiktok.com/@loyalsystem_oficial",
            "youtube_url": "",
            "address_text": "Bogotá · Sede Laboratorio",
            "schedule_text": "Lun a Sáb · 9am - 6pm",
        },
        follow_redirects=True,
    )
    assert "WhatsApp y redes sociales guardados" in cfg_resp.text

    # Cliente entra al portal y solicita un servicio -> debe aparecer el banner con enlace wa.me al 573112223344
    tc.post("/portal/lookup", data={"query": "3145829041"}, follow_redirects=False)
    req_resp = tc.post(
        "/portal/requests",
        data={
            "service_id": "repotenciacion",
            "device_info": "Lenovo ThinkPad T14",
            "notes": "Instalar SSD NVMe de 1TB y 16GB RAM",
        },
        follow_redirects=True,
    )
    assert "Avisar por WhatsApp ahora" in req_resp.text
    assert "https://wa.me/573112223344" in req_resp.text
    assert "instagram.com/loyalsystem_oficial" in req_resp.text
    assert "← Inicio" in req_resp.text

    # Endpoint de alertas en vivo del panel admin refleja la nueva solicitud pendiente
    alerts = tc.get("/api/admin/alerts").json()
    assert alerts["pending_requests_count"] >= 2
    assert alerts["latest_request"]["service_name"] == "Repotenciación"


def test_featured_product_popup_crud_and_portal_display(client_and_db):
    tc, _ = client_and_db

    # El producto semilla debe aparecer en el popup del portal
    portal_html = tc.get("/portal").text
    assert 'id="promo-product-modal"' in portal_html
    assert "Portátil Empresarial HP ProBook 450 G8" in portal_html
    assert "Me interesa" in portal_html

    # Admin publica un nuevo equipo y lo marca como Popup activo (desactiva el anterior como popup)
    login_admin(tc)
    save_resp = tc.post(
        "/admin/catalog/products",
        data={
            "product_id": "",
            "title": "Dell Latitude 5420 · Core i7 · 16GB",
            "badge_text": "OFERTA ESPECIAL",
            "description": "Portátil ultraliviano verificado en laboratorio.",
            "specs": "Core i7 · 16GB RAM · SSD 512GB NVMe",
            "price_cop": "1850000",
            "points_bonus": "600",
            "image_url": "",
            "is_featured_popup": "1",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert "Producto publicado" in save_resp.text

    # Ahora el portal muestra el nuevo producto en el popup
    updated_portal = tc.get("/portal").text
    assert "Dell Latitude 5420 · Core i7 · 16GB" in updated_portal
    assert "OFERTA ESPECIAL" in updated_portal
    assert "+600 pts" in updated_portal


def test_product_image_upload_serving_and_validation(client_and_db, tmp_path):
    from app.config import BASE_DIR

    tc, database = client_and_db
    login_admin(tc)
    products_dir = BASE_DIR / "static" / "img" / "products"
    before_files = set(products_dir.iterdir()) if products_dir.exists() else set()

    try:
        # 1. Subir un archivo que NO es imagen debe rechazarse
        bad_resp = tc.post(
            "/admin/catalog/products",
            data={
                "product_id": "",
                "title": "Equipo Inválido",
                "price_cop": "1000000",
                "points_bonus": "100",
                "is_featured_popup": "0",
                "is_active": "1",
            },
            files={"image_file": ("malicioso.png", b"esto no es un png", "image/png")},
            follow_redirects=True,
        )
        assert "Formato de imagen no permitido" in bad_resp.text

        # 2. Subir una imagen PNG válida (1x1 px mínimo)
        valid_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
            b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        ok_resp = tc.post(
            "/admin/catalog/products",
            data={
                "product_id": "prod_01",
                "title": "Portátil HP con Foto",
                "badge_text": "DESTACADO",
                "description": "Con foto cargada desde admin.",
                "specs": "Core i5 · 16GB",
                "price_cop": "1500000",
                "points_bonus": "500",
                "is_featured_popup": "1",
                "is_active": "1",
            },
            files={"image_file": ("hp.png", valid_png, "image/png")},
            follow_redirects=True,
        )
        assert "Producto actualizado" in ok_resp.text

        prod = database.query_one("SELECT image_url FROM promo_products WHERE id = 'prod_01'")
        assert prod["image_url"].startswith("/media/products/prod_01")

        img_resp = tc.get(prod["image_url"])
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"] == "image/png"
        assert img_resp.content == valid_png

        # Verificar que en local también se guardó copia en static/img/products/ y aparece en el selector
        after_files = set(products_dir.iterdir()) - before_files
        assert len(after_files) == 1
        saved_copy = next(iter(after_files))
        catalog_html = tc.get("/admin/catalog").text
        assert saved_copy.name in catalog_html
    finally:
        # Limpiar archivo temporal de prueba en static/img/products/
        if products_dir.exists():
            for extra in set(products_dir.iterdir()) - before_files:
                extra.unlink(missing_ok=True)


def test_request_status_change_generates_client_whatsapp_notification(client_and_db):
    tc, database = client_and_db
    login_admin(tc)

    # Cambiar estado de req_01 (cli_03 - Laura Sofía Gómez, +57 321 710 3348) a "Listo para entrega"
    resp = tc.post(
        "/admin/requests/req_01/status",
        data={"status": "Listo para entrega", "return_to": "/admin"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "Estado actualizado · Notificar al cliente" in resp.text
    assert "https://wa.me/573217103348" in resp.text
    assert "Listo%20para%20entrega" in resp.text
    assert database.query_one("SELECT status FROM service_requests WHERE id = 'req_01'")["status"] == "Listo para entrega"



