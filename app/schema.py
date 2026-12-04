"""Esquema relacional SQLite / Turso y datos iniciales consistentes de LoyalSystem."""

from __future__ import annotations

import json
from typing import Any

from app.config import Settings, settings
from app.db import Database
from app.domain import normalize_phone, utc_now_iso
from app.security import hash_password

SCHEMA_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS admin_users (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        full_name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS loyalty_config (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        mode TEXT NOT NULL DEFAULT 'hybrid',
        amount_per_point INTEGER NOT NULL DEFAULT 1000,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS services_catalog (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        short_name TEXT NOT NULL,
        description TEXT NOT NULL,
        base_points INTEGER NOT NULL,
        suggested_price INTEGER NOT NULL,
        highlights_json TEXT NOT NULL,
        warranty_note TEXT NOT NULL,
        icon_key TEXT NOT NULL DEFAULT 'wrench',
        is_active INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rewards_catalog (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        points_cost INTEGER NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS clients (
        id TEXT PRIMARY KEY,
        full_name TEXT NOT NULL,
        phone TEXT NOT NULL,
        phone_normalized TEXT NOT NULL UNIQUE,
        email_or_doc TEXT NOT NULL DEFAULT '',
        client_type TEXT NOT NULL DEFAULT 'Particular',
        notes TEXT NOT NULL DEFAULT '',
        points INTEGER NOT NULL DEFAULT 0,
        total_earned INTEGER NOT NULL DEFAULT 0,
        total_redeemed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_activity_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS point_transactions (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('earned', 'redeemed', 'adjustment')),
        points INTEGER NOT NULL,
        balance_after INTEGER NOT NULL,
        service_id TEXT,
        service_name TEXT NOT NULL,
        reason TEXT NOT NULL,
        amount_cop INTEGER,
        device_info TEXT,
        voucher_code TEXT,
        voucher_status TEXT CHECK (voucher_status IS NULL OR voucher_status IN ('Pendiente', 'Entregado')),
        created_by TEXT NOT NULL DEFAULT 'lab',
        created_at TEXT NOT NULL,
        FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS service_requests (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        service_id TEXT NOT NULL,
        service_name TEXT NOT NULL,
        device_info TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'Pendiente',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS site_settings (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        lab_whatsapp TEXT NOT NULL DEFAULT '+57 300 000 0000',
        whatsapp_webhook_url TEXT NOT NULL DEFAULT '',
        instagram_url TEXT NOT NULL DEFAULT '',
        facebook_url TEXT NOT NULL DEFAULT '',
        tiktok_url TEXT NOT NULL DEFAULT '',
        youtube_url TEXT NOT NULL DEFAULT '',
        address_text TEXT NOT NULL DEFAULT 'Laboratorio Técnico LoyalSystem · Atención con cita previa',
        schedule_text TEXT NOT NULL DEFAULT 'Lunes a Sábado · 9:00 a.m. – 6:00 p.m.',
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS promo_products (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        badge_text TEXT NOT NULL DEFAULT 'EN VENTA · DESTACADO',
        description TEXT NOT NULL,
        specs TEXT NOT NULL DEFAULT '',
        price_cop INTEGER NOT NULL,
        points_bonus INTEGER NOT NULL DEFAULT 500,
        image_url TEXT NOT NULL DEFAULT '',
        is_featured_popup INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS product_images (
        product_id TEXT PRIMARY KEY,
        content_type TEXT NOT NULL,
        data_base64 TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (product_id) REFERENCES promo_products(id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_clients_last_activity ON clients(last_activity_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_tx_client_created ON point_transactions(client_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_tx_created ON point_transactions(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_req_client_status ON service_requests(client_id, status)",
]

SEED_SERVICES: list[dict[str, Any]] = [
    {
        "id": "hardware_maintenance",
        "name": "Mantenimiento de Hardware",
        "short_name": "Mantenimiento Hardware",
        "description": (
            "Limpieza interna profunda, cambio de pasta térmica de alto rendimiento, "
            "lubricación de ventiladores y revisión eléctrica completa."
        ),
        "base_points": 150,
        "suggested_price": 90000,
        "highlights": [
            "Limpieza ultrasónica / antiestática de placa",
            "Pasta térmica de alta conductividad",
            "Pruebas de temperatura bajo carga",
        ],
        "warranty_note": "Garantía de 30 días sobre mano de obra",
        "icon_key": "wrench",
        "sort_order": 1,
    },
    {
        "id": "software_maintenance",
        "name": "Mantenimiento de Software",
        "short_name": "Mantenimiento Software",
        "description": (
            "Optimización del sistema operativo, eliminación de malware, actualización "
            "de controladores oficiales y respaldo preventivo."
        ),
        "base_points": 100,
        "suggested_price": 70000,
        "highlights": [
            "Depuración de arranque y servicios",
            "Controladores oficiales y BIOS al día",
            "Escaneo profundo de seguridad",
        ],
        "warranty_note": "Soporte post-servicio incluido 15 días",
        "icon_key": "terminal",
        "sort_order": 2,
    },
    {
        "id": "data_recovery",
        "name": "Recuperación de Datos",
        "short_name": "Recuperación de Datos",
        "description": (
            "Rescate profesional de información en discos HDD, unidades SSD, memorias USB "
            "y particiones dañadas con diagnóstico de integridad."
        ),
        "base_points": 250,
        "suggested_price": 180000,
        "highlights": [
            "Clonación sector a sector segura",
            "Recuperación de particiones eliminadas",
            "Entrega en medio externo verificado",
        ],
        "warranty_note": "Confidencialidad y privacidad garantizadas",
        "icon_key": "hard-drive",
        "sort_order": 3,
    },
    {
        "id": "repotenciacion",
        "name": "Repotenciación",
        "short_name": "Repotenciación",
        "description": (
            "Actualización de almacenamiento a SSD NVMe/SATA, ampliación de memoria RAM "
            "dual-channel y calibración de rendimiento general."
        ),
        "base_points": 300,
        "suggested_price": 260000,
        "highlights": [
            "Migración de sistema sin pérdida de datos",
            "Aumento hasta 5x en velocidad de lectura",
            "Asesoría de compatibilidad hardware",
        ],
        "warranty_note": "Instalación certificada y test de estrés",
        "icon_key": "cpu",
        "sort_order": 4,
    },
    {
        "id": "laptop_sales",
        "name": "Compra y Venta de Portátiles",
        "short_name": "Portátiles Compra/Venta",
        "description": (
            "Portátiles empresariales y de estudio verificados en laboratorio "
            "(HP ProBook, Dell Latitude, Lenovo ThinkPad) con opción de retoma."
        ),
        "base_points": 500,
        "suggested_price": 650000,
        "highlights": [
            "Equipos testeados en batería, pantalla y SSD",
            "Windows instalado y cargador original",
            "Recibimos tu equipo actual en parte de pago",
        ],
        "warranty_note": "Garantía directa de laboratorio LoyalSystem",
        "icon_key": "laptop",
        "sort_order": 5,
    },
    {
        "id": "windows_office_license",
        "name": "Activación de Licencia de Windows y Paquete de Office",
        "short_name": "Licencias Windows / Office",
        "description": (
            "Activación genuina de licencia Windows (vitalicia) y paquete ofimático "
            "Microsoft Office (duración 1 año / corporativa)."
        ),
        "base_points": 120,
        "suggested_price": 85000,
        "highlights": [
            "Activación de Windows - licencia vitalicia",
            "Activación de paquete ofimático - 1 año",
            "Actualizaciones oficiales habilitadas",
        ],
        "warranty_note": "Soporte de activación y validación directa",
        "icon_key": "key",
        "sort_order": 6,
    },
]

SEED_REWARDS: list[dict[str, Any]] = [
    {
        "id": "rew_diag",
        "title": "Diagnóstico Técnico Prioritario",
        "description": "Revisión completa de hardware y salud de disco sin costo de ingreso.",
        "points_cost": 100,
        "sort_order": 1,
    },
    {
        "id": "rew_soft",
        "title": "Optimización de Software Express",
        "description": "Limpieza de archivos temporales, actualización de drivers y antivirus.",
        "points_cost": 200,
        "sort_order": 2,
    },
    {
        "id": "rew_license",
        "title": "Activación Licencia Windows / Office",
        "description": "Canje directo por activación de licencia Windows vitalicia o paquete Office.",
        "points_cost": 350,
        "sort_order": 3,
    },
    {
        "id": "rew_hw",
        "title": "Mantenimiento Preventivo Hardware",
        "description": "Limpieza física completa y cambio de pasta térmica de alto rendimiento.",
        "points_cost": 450,
        "sort_order": 4,
    },
    {
        "id": "rew_upgrade",
        "title": "Bono $50.000 en Repotenciación o Portátil",
        "description": "Descuento aplicable en compra de portátil o actualización SSD + RAM.",
        "points_cost": 600,
        "sort_order": 5,
    },
]

SEED_CLIENTS: list[dict[str, Any]] = [
    {
        "id": "cli_01",
        "full_name": "Carlos Andrés Mendoza",
        "phone": "+57 314 582 9041",
        "email_or_doc": "cmendoza@estudioarquitectura.co",
        "client_type": "Gamer / Pro",
        "notes": "Portátil HP ProBook 450 G8 · Interesado en ampliación a 32GB RAM y mantenimiento semestral.",
        "points": 420,
        "total_earned": 620,
        "total_redeemed": 200,
        "created_at": "2026-09-14T10:15:00.000Z",
        "last_activity_at": "2026-11-20T16:40:00.000Z",
    },
    {
        "id": "cli_02",
        "full_name": "Inversiones TechNova S.A.S.",
        "phone": "+57 300 849 1120",
        "email_or_doc": "NIT 901.452.880-3 · compras@technova.co",
        "client_type": "Empresa",
        "notes": "Flota de 8 portátiles corporativos · Renovación anual de licencias Office y mantenimiento preventivo.",
        "points": 890,
        "total_earned": 1240,
        "total_redeemed": 350,
        "created_at": "2026-08-05T09:00:00.000Z",
        "last_activity_at": "2026-11-24T11:20:00.000Z",
    },
    {
        "id": "cli_03",
        "full_name": "Laura Sofía Gómez",
        "phone": "+57 321 710 3348",
        "email_or_doc": "lauragomez.ing@gmail.com",
        "client_type": "Estudiante",
        "notes": "Portátil Lenovo IdeaPad 3 · Compró equipo reacondicionado para ingeniería y activación Windows 10.",
        "points": 620,
        "total_earned": 620,
        "total_redeemed": 0,
        "created_at": "2026-10-28T14:30:00.000Z",
        "last_activity_at": "2026-11-18T15:10:00.000Z",
    },
    {
        "id": "cli_04",
        "full_name": "Andrés Felipe Ruiz",
        "phone": "+57 310 492 6715",
        "email_or_doc": "CC 1.098.742.510",
        "client_type": "Particular",
        "notes": "Disco externo WD 1TB recuperado · Pendiente repotenciación de PC de escritorio con SSD NVMe.",
        "points": 250,
        "total_earned": 250,
        "total_redeemed": 0,
        "created_at": "2026-11-09T11:05:00.000Z",
        "last_activity_at": "2026-11-09T17:45:00.000Z",
    },
]

# Libro contable 100% consistente con SEED_CLIENTS (incluye tx_00 inicial de cli_01 por +200 pts)
SEED_TRANSACTIONS: list[dict[str, Any]] = [
    {
        "id": "tx_00",
        "client_id": "cli_01",
        "type": "earned",
        "points": 200,
        "balance_after": 200,
        "service_id": "hardware_maintenance",
        "service_name": "Mantenimiento de Hardware",
        "reason": "Limpieza profunda inicial y cambio de pasta térmica de alto rendimiento",
        "amount_cop": 100000,
        "device_info": "HP ProBook 450 G8",
        "voucher_code": None,
        "voucher_status": None,
        "created_by": "admin",
        "created_at": "2026-09-14T10:30:00.000Z",
    },
    {
        "id": "tx_01",
        "client_id": "cli_02",
        "type": "earned",
        "points": 1240,
        "balance_after": 1240,
        "service_id": "hardware_maintenance",
        "service_name": "Mantenimiento de Hardware",
        "reason": "Mantenimiento preventivo y pasta térmica para 4 portátiles corporativos",
        "amount_cop": 360000,
        "device_info": "4x Lenovo ThinkPad T14",
        "voucher_code": None,
        "voucher_status": None,
        "created_by": "admin",
        "created_at": "2026-09-22T14:00:00.000Z",
    },
    {
        "id": "tx_02",
        "client_id": "cli_01",
        "type": "redeemed",
        "points": 200,
        "balance_after": 0,
        "service_id": None,
        "service_name": "Canje: Optimización de Software Express",
        "reason": "Canje por depuración de sistema y actualización de BIOS",
        "amount_cop": None,
        "device_info": None,
        "voucher_code": "LS-SW200A",
        "voucher_status": "Entregado",
        "created_by": "admin",
        "created_at": "2026-10-12T10:25:00.000Z",
    },
    {
        "id": "tx_03",
        "client_id": "cli_04",
        "type": "earned",
        "points": 250,
        "balance_after": 250,
        "service_id": "data_recovery",
        "service_name": "Recuperación de Datos",
        "reason": "Rescate completo de 340 GB en disco externo con sectores dañados",
        "amount_cop": 180000,
        "device_info": "WD Elements 1TB",
        "voucher_code": None,
        "voucher_status": None,
        "created_by": "admin",
        "created_at": "2026-11-09T17:45:00.000Z",
    },
    {
        "id": "tx_04",
        "client_id": "cli_03",
        "type": "earned",
        "points": 620,
        "balance_after": 620,
        "service_id": "laptop_sales",
        "service_name": "Compra y Venta de Portátiles",
        "reason": "Compra de portátil ProBook revisado con Windows 10 y cargador original",
        "amount_cop": 650000,
        "device_info": "HP ProBook 450 · Core i5",
        "voucher_code": None,
        "voucher_status": None,
        "created_by": "admin",
        "created_at": "2026-11-18T15:10:00.000Z",
    },
    {
        "id": "tx_05",
        "client_id": "cli_01",
        "type": "earned",
        "points": 420,
        "balance_after": 420,
        "service_id": "repotenciacion",
        "service_name": "Repotenciación",
        "reason": "Instalación SSD NVMe 1TB + migración de sistema operativo",
        "amount_cop": 320000,
        "device_info": "HP ProBook 450 G8",
        "voucher_code": None,
        "voucher_status": None,
        "created_by": "admin",
        "created_at": "2026-11-20T16:40:00.000Z",
    },
    {
        "id": "tx_06",
        "client_id": "cli_02",
        "type": "redeemed",
        "points": 350,
        "balance_after": 890,
        "service_id": None,
        "service_name": "Canje: Activación Licencia Windows / Office",
        "reason": "Redención por activación de licencia Office 1 año en equipo gerencia",
        "amount_cop": None,
        "device_info": None,
        "voucher_code": "LS-OF350B",
        "voucher_status": "Entregado",
        "created_by": "admin",
        "created_at": "2026-11-24T11:20:00.000Z",
    },
]

SEED_REQUESTS: list[dict[str, Any]] = [
    {
        "id": "req_01",
        "client_id": "cli_03",
        "service_id": "hardware_maintenance",
        "service_name": "Mantenimiento de Hardware",
        "device_info": "HP ProBook 450",
        "notes": "Limpieza preventiva y revisión de temperatura antes de parciales.",
        "status": "Pendiente",
        "created_at": "2026-11-25T16:10:00.000Z",
        "updated_at": "2026-11-25T16:10:00.000Z",
    }
]


def init_db(database: Database, cfg: Settings | None = None) -> None:
    """Crea tablas si no existen y siembra configuración, catálogo, admin y datos de ejemplo."""
    active_cfg = cfg or settings
    database.execute_transaction([(sql, ()) for sql in SCHEMA_STATEMENTS])

    now = utc_now_iso()

    # 1. Usuario administrador inicial
    existing_admin = database.query_one("SELECT id FROM admin_users LIMIT 1")
    if not existing_admin:
        database.execute(
            """
            INSERT INTO admin_users (id, username, password_hash, full_name, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "adm_01",
                active_cfg.admin_username,
                hash_password(active_cfg.admin_password),
                active_cfg.admin_full_name,
                now,
            ),
        )

    # 2. Configuración inicial de fidelización
    existing_cfg = database.query_one("SELECT id FROM loyalty_config WHERE id = 1")
    if not existing_cfg:
        database.execute(
            "INSERT INTO loyalty_config (id, mode, amount_per_point, updated_at) VALUES (1, 'hybrid', 1000, ?)",
            (now,),
        )

    # 3. Catálogo de servicios
    existing_svc = database.query_one("SELECT id FROM services_catalog LIMIT 1")
    if not existing_svc:
        seed_catalog_services(database)

    # 4. Catálogo de recompensas
    existing_rew = database.query_one("SELECT id FROM rewards_catalog LIMIT 1")
    if not existing_rew:
        seed_catalog_rewards(database)

    # 5. Clientes y movimientos iniciales (solo si la base está completamente vacía)
    existing_cli = database.query_one("SELECT id FROM clients LIMIT 1")
    existing_tx = database.query_one("SELECT id FROM point_transactions LIMIT 1")
    if not existing_cli and not existing_tx:
        seed_demo_records(database)

    # 6. Configuración de WhatsApp y redes sociales del laboratorio
    existing_site = database.query_one("SELECT id FROM site_settings WHERE id = 1")
    if not existing_site:
        database.execute(
            """
            INSERT INTO site_settings
            (id, lab_whatsapp, whatsapp_webhook_url, instagram_url, facebook_url,
             tiktok_url, youtube_url, address_text, schedule_text, updated_at)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                active_cfg.lab_whatsapp,
                active_cfg.whatsapp_webhook_url,
                "https://instagram.com/loyalsystem",
                "https://facebook.com/loyalsystem",
                "https://tiktok.com/@loyalsystem",
                "",
                "Laboratorio Técnico LoyalSystem · Soporte en Hardware y Software",
                "Lunes a Sábado · 9:00 a.m. – 6:00 p.m.",
                now,
            ),
        )

    # 7. Producto destacado en venta (para ventana emergente promocional)
    existing_prod = database.query_one("SELECT id FROM promo_products LIMIT 1")
    if not existing_prod:
        database.execute(
            """
            INSERT INTO promo_products
            (id, title, badge_text, description, specs, price_cop, points_bonus,
             image_url, is_featured_popup, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?)
            """,
            (
                "prod_01",
                "Portátil Empresarial HP ProBook 450 G8",
                "EQUIPO EN VENTA · VERIFICADO EN LABORATORIO",
                (
                    "Equipo corporativo revisado y certificado por LoyalSystem, con mantenimiento "
                    "preventivo recién hecho, Windows activado, cargador original y garantía directa."
                ),
                "Intel Core i5 · 16 GB RAM · SSD NVMe 512 GB · Pantalla 15.6\" FHD · Garantía directa",
                1450000,
                500,
                "",
                now,
            ),
        )


def seed_catalog_services(database: Database) -> None:
    stmts = []
    for svc in SEED_SERVICES:
        stmts.append(
            (
                """
                INSERT OR REPLACE INTO services_catalog
                (id, name, short_name, description, base_points, suggested_price,
                 highlights_json, warranty_note, icon_key, is_active, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    svc["id"],
                    svc["name"],
                    svc["short_name"],
                    svc["description"],
                    svc["base_points"],
                    svc["suggested_price"],
                    json.dumps(svc["highlights"], ensure_ascii=False),
                    svc["warranty_note"],
                    svc["icon_key"],
                    svc["sort_order"],
                ),
            )
        )
    database.execute_transaction(stmts)


def seed_catalog_rewards(database: Database) -> None:
    stmts = []
    for rew in SEED_REWARDS:
        stmts.append(
            (
                """
                INSERT OR REPLACE INTO rewards_catalog
                (id, title, description, points_cost, is_active, sort_order)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (
                    rew["id"],
                    rew["title"],
                    rew["description"],
                    rew["points_cost"],
                    rew["sort_order"],
                ),
            )
        )
    database.execute_transaction(stmts)


def seed_demo_records(database: Database) -> None:
    """Inserta los 4 clientes, 7 transacciones consistentes y 1 solicitud de ejemplo."""
    stmts: list[tuple[str, tuple[Any, ...]]] = []
    for cli in SEED_CLIENTS:
        stmts.append(
            (
                """
                INSERT INTO clients
                (id, full_name, phone, phone_normalized, email_or_doc, client_type, notes,
                 points, total_earned, total_redeemed, created_at, last_activity_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cli["id"],
                    cli["full_name"],
                    cli["phone"],
                    normalize_phone(cli["phone"]),
                    cli["email_or_doc"],
                    cli["client_type"],
                    cli["notes"],
                    cli["points"],
                    cli["total_earned"],
                    cli["total_redeemed"],
                    cli["created_at"],
                    cli["last_activity_at"],
                ),
            )
        )
    for tx in SEED_TRANSACTIONS:
        stmts.append(
            (
                """
                INSERT INTO point_transactions
                (id, client_id, type, points, balance_after, service_id, service_name,
                 reason, amount_cop, device_info, voucher_code, voucher_status, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx["id"],
                    tx["client_id"],
                    tx["type"],
                    tx["points"],
                    tx["balance_after"],
                    tx["service_id"],
                    tx["service_name"],
                    tx["reason"],
                    tx["amount_cop"],
                    tx["device_info"],
                    tx["voucher_code"],
                    tx["voucher_status"],
                    tx["created_by"],
                    tx["created_at"],
                ),
            )
        )
    for req in SEED_REQUESTS:
        stmts.append(
            (
                """
                INSERT INTO service_requests
                (id, client_id, service_id, service_name, device_info, notes, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req["id"],
                    req["client_id"],
                    req["service_id"],
                    req["service_name"],
                    req["device_info"],
                    req["notes"],
                    req["status"],
                    req["created_at"],
                    req["updated_at"],
                ),
            )
        )
    database.execute_transaction(stmts)
