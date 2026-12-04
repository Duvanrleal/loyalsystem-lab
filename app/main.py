"""Aplicación principal FastAPI + Jinja2 para LoyalSystem (Turso / SQLite)."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR, Settings, settings
from app.db import Database, DatabaseError, db as default_db
from app.domain import (
    CLIENT_TYPES,
    REQUEST_STATUSES,
    build_status_whatsapp_message,
    build_whatsapp_url,
    calculate_suggested_points,
    format_currency,
    format_date_short,
    format_datetime,
    format_number,
)
from app.repository import BusinessError, LoyaltyRepository
from app.schema import init_db
from app.security import sign_payload, verify_payload

ADMIN_COOKIE = "ls_admin_session"
PORTAL_COOKIE = "ls_portal_client"
FLASH_COOKIE = "ls_flash"
WA_NOTIFY_COOKIE = "ls_wa_notify"
ADMIN_WA_COOKIE = "ls_admin_wa_notify"


ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PRODUCT_IMAGE_BYTES = 1_572_864  # 1.5 MB


def _detect_image_type(raw_bytes: bytes) -> tuple[str, str] | None:
    """Valida firma binaria (magic bytes) y devuelve (content_type, extension)."""
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def _list_project_product_images(products_dir: Path) -> list[dict[str, str]]:
    if not products_dir.exists():
        return []
    found: list[dict[str, str]] = []
    for entry in sorted(products_dir.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_file() and entry.suffix.lower() in ALLOWED_IMAGE_EXTS:
            found.append(
                {
                    "name": entry.name,
                    "url": f"/static/img/products/{entry.name}",
                }
            )
    return found


def _safe_redirect_path(target: str | None, fallback: str = "/admin") -> str:
    if not target:
        return fallback
    cleaned = target.strip()
    if cleaned.startswith("/") and not cleaned.startswith("//"):
        return cleaned
    return fallback


def create_app(database: Database | None = None, cfg: Settings | None = None) -> FastAPI:
    """Factoría de aplicación FastAPI (facilita pruebas aisladas y despliegue en Vercel)."""
    active_cfg = cfg or settings
    active_db = database or default_db
    repo = LoyaltyRepository(active_db)

    init_lock = threading.Lock()
    db_initialized = {"done": False}

    def ensure_db_ready() -> None:
        if db_initialized["done"]:
            return
        with init_lock:
            if not db_initialized["done"]:
                init_db(active_db, active_cfg)
                db_initialized["done"] = True

    app = FastAPI(
        title="LoyalSystem — Gestión de Clientes y Puntos",
        version="2.0.0",
        docs_url=None if active_cfg.is_production else "/api/docs",
        redoc_url=None,
    )

    static_dir = BASE_DIR / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
    templates.env.filters["currency"] = format_currency
    templates.env.filters["num"] = format_number
    templates.env.filters["date_short"] = format_date_short
    templates.env.filters["datetime"] = format_datetime
    templates.env.filters["wa_url"] = build_whatsapp_url
    templates.env.globals["status_wa_url"] = lambda phone, name, svc, dev, st: build_whatsapp_url(
        phone, build_status_whatsapp_message(name, svc, dev, st)
    )

    @app.middleware("http")
    async def db_init_middleware(request: Request, call_next: Any) -> Response:
        if not request.url.path.startswith("/static"):
            ensure_db_ready()
        return await call_next(request)

    # ------------------------------------------------------------------
    # Helpers de sesión, flash y renderizado
    # ------------------------------------------------------------------
    def get_admin_session(request: Request) -> dict[str, Any] | None:
        return verify_payload(request.cookies.get(ADMIN_COOKIE), active_cfg.secret_key)

    def get_portal_client_id(request: Request) -> str | None:
        payload = verify_payload(request.cookies.get(PORTAL_COOKIE), active_cfg.secret_key)
        return str(payload["client_id"]) if payload and payload.get("client_id") else None

    def consume_flash(request: Request) -> dict[str, str] | None:
        data = verify_payload(request.cookies.get(FLASH_COOKIE), active_cfg.secret_key)
        if data and data.get("title"):
            return {
                "type": str(data.get("type", "info")),
                "title": str(data.get("title", "")),
                "description": str(data.get("description", "")),
            }
        return None

    def set_flash(response: Response, msg_type: str, title: str, description: str = "") -> None:
        token = sign_payload(
            {"type": msg_type, "title": title, "description": description},
            active_cfg.secret_key,
            max_age_seconds=120,
        )
        response.set_cookie(
            FLASH_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=active_cfg.is_production,
            max_age=120,
            path="/",
        )

    def redirect_with_flash(
        url: str, msg_type: str, title: str, description: str = ""
    ) -> RedirectResponse:
        resp = RedirectResponse(url=url, status_code=303)
        set_flash(resp, msg_type, title, description)
        return resp

    def render(request: Request, template_name: str, context: dict[str, Any], status_code: int = 200) -> HTMLResponse:
        flash = consume_flash(request)
        admin_wa_notify = verify_payload(request.cookies.get(ADMIN_WA_COOKIE), active_cfg.secret_key)
        full_ctx = {
            "request": request,
            "flash": flash,
            "admin_wa_notify": admin_wa_notify,
            "client_types": CLIENT_TYPES,
            "request_statuses": REQUEST_STATUSES,
            "db_backend": active_db.backend_name,
            **context,
        }
        resp = templates.TemplateResponse(request, template_name, full_ctx, status_code=status_code)
        if flash:
            resp.delete_cookie(FLASH_COOKIE, path="/")
        if admin_wa_notify:
            resp.delete_cookie(ADMIN_WA_COOKIE, path="/")
        return resp

    def admin_shared_context(admin_user: dict[str, Any], active_tab: str, nav_label: str) -> dict[str, Any]:
        services = repo.list_services(active_only=True)
        rewards = repo.list_rewards(active_only=True)
        config = repo.get_config()
        all_clients_simple = repo.list_all_clients_simple()
        admin_alerts = repo.get_admin_alerts_summary()
        site_settings = repo.get_site_settings()
        return {
            "admin_user": admin_user,
            "active_tab": active_tab,
            "nav_label": nav_label,
            "modal_clients": all_clients_simple,
            "modal_services": services,
            "modal_rewards": rewards,
            "config": config,
            "admin_alerts": admin_alerts,
            "site_settings": site_settings,
            "services_json": json.dumps(
                {
                    s["id"]: {
                        "base_points": s["base_points"],
                        "suggested_price": s["suggested_price"],
                        "description": s["description"],
                        "name": s["name"],
                    }
                    for s in services
                },
                ensure_ascii=False,
            ),
            "config_json": json.dumps(
                {"mode": config["mode"], "amount_per_point": config["amount_per_point"]},
                ensure_ascii=False,
            ),
        }

    # ==================================================================
    # RUTAS PÚBLICAS Y PORTAL DEL CLIENTE
    # ==================================================================
    @app.get("/", response_class=HTMLResponse)
    def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/portal", status_code=302)

    @app.get("/portal", response_class=HTMLResponse)
    def portal_home(request: Request) -> HTMLResponse:
        client_id = get_portal_client_id(request)
        active_client = repo.get_client(client_id) if client_id else None
        services = repo.list_services(active_only=True)
        rewards = repo.list_rewards(active_only=True)
        config = repo.get_config()

        client_txs: list[dict[str, Any]] = []
        client_reqs: list[dict[str, Any]] = []
        next_reward: dict[str, Any] | None = rewards[0] if rewards else None
        unlocked_count = 0
        progress_pct = 0

        if active_client:
            client_txs = repo.list_client_transactions(active_client["id"])
            client_reqs = repo.list_client_requests(active_client["id"])
            pts = int(active_client["points"])
            unlocked_count = sum(1 for r in rewards if pts >= int(r["points_cost"]))
            upcoming = next((r for r in rewards if int(r["points_cost"]) > pts), None)
            next_reward = upcoming or (rewards[-1] if rewards else None)
            if next_reward and int(next_reward["points_cost"]) > 0:
                progress_pct = min(100, round((pts / int(next_reward["points_cost"])) * 100))

        demo_clients = repo.list_top_clients(4) if active_cfg.show_demo_hints else []
        site_settings = repo.get_site_settings()
        featured_product = repo.get_featured_popup_product()
        wa_notify = verify_payload(request.cookies.get(WA_NOTIFY_COOKIE), active_cfg.secret_key)

        resp = render(
            request,
            "portal.html",
            {
                "active_client": active_client,
                "services": services,
                "rewards": rewards,
                "config": config,
                "client_transactions": client_txs,
                "client_requests": client_reqs,
                "next_reward": next_reward,
                "unlocked_count": unlocked_count,
                "progress_pct": progress_pct,
                "show_demo_hints": active_cfg.show_demo_hints,
                "demo_clients": demo_clients,
                "is_admin_logged_in": get_admin_session(request) is not None,
                "site_settings": site_settings,
                "featured_product": featured_product,
                "wa_notify": wa_notify,
            },
        )
        if wa_notify:
            resp.delete_cookie(WA_NOTIFY_COOKIE, path="/")
        return resp

    @app.post("/portal/lookup")
    def portal_lookup(query: str = Form(...)) -> RedirectResponse:
        client = repo.lookup_client_exact(query)
        if not client:
            return redirect_with_flash(
                "/portal",
                "error",
                "Cuenta no encontrada",
                "Verifica tu número de WhatsApp completo, correo o documento exacto, o regístrate como cliente nuevo.",
            )
        resp = redirect_with_flash(
            "/portal",
            "success",
            f"Bienvenido, {client['full_name']}",
            f"Saldo disponible: {format_number(client['points'])} puntos.",
        )
        token = sign_payload({"client_id": client["id"]}, active_cfg.secret_key, max_age_seconds=86400 * 14)
        resp.set_cookie(
            PORTAL_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=active_cfg.is_production,
            max_age=86400 * 14,
            path="/",
        )
        return resp

    @app.post("/portal/register")
    def portal_register(
        full_name: str = Form(...),
        phone: str = Form(...),
        email_or_doc: str = Form(""),
        client_type: str = Form("Particular"),
        notes: str = Form(""),
    ) -> RedirectResponse:
        try:
            client = repo.create_client(
                full_name=full_name,
                phone=phone,
                email_or_doc=email_or_doc,
                client_type=client_type,
                notes=notes,
                initial_points=0,
                created_by="portal",
            )
        except BusinessError as exc:
            return redirect_with_flash("/portal", "error", "No se pudo completar el registro", str(exc))

        resp = redirect_with_flash(
            "/portal",
            "success",
            "Tarjeta LoyalSystem creada",
            f"Bienvenido {client['full_name']}. Ya puedes solicitar servicios y acumular puntos.",
        )
        token = sign_payload({"client_id": client["id"]}, active_cfg.secret_key, max_age_seconds=86400 * 14)
        resp.set_cookie(
            PORTAL_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=active_cfg.is_production,
            max_age=86400 * 14,
            path="/",
        )
        return resp

    @app.post("/portal/logout")
    def portal_logout() -> RedirectResponse:
        resp = redirect_with_flash("/portal", "info", "Sesión cerrada", "Puedes consultar otra tarjeta cuando quieras.")
        resp.delete_cookie(PORTAL_COOKIE, path="/")
        return resp

    @app.post("/portal/redeem")
    def portal_redeem(request: Request, reward_id: str = Form(...)) -> RedirectResponse:
        client_id = get_portal_client_id(request)
        if not client_id:
            return redirect_with_flash("/portal", "error", "Sesión expirada", "Ingresa nuevamente a tu tarjeta.")
        reward = repo.get_reward(reward_id)
        if not reward or not reward["is_active"]:
            return redirect_with_flash("/portal", "error", "Recompensa no disponible", "Selecciona otro beneficio.")
        try:
            result = repo.redeem_points(
                client_id=client_id,
                points_to_redeem=int(reward["points_cost"]),
                reward_title=f"Canje Portal: {reward['title']}",
                reason=f"Canjeado por el cliente desde su portal ({reward['title']})",
                from_portal=True,
                created_by="portal",
            )
        except BusinessError as exc:
            return redirect_with_flash("/portal#recompensas", "error", "Canje rechazado", str(exc))

        return redirect_with_flash(
            "/portal#mi-historial",
            "success",
            f"Canje confirmado · Código {result['voucher_code']}",
            f"Presenta el código {result['voucher_code']} en el laboratorio. Nuevo saldo: {format_number(result['new_balance'])} pts.",
        )

    @app.post("/portal/requests")
    def portal_create_request(
        request: Request,
        service_id: str = Form(...),
        device_info: str = Form(""),
        notes: str = Form(...),
    ) -> RedirectResponse:
        client_id = get_portal_client_id(request)
        if not client_id:
            return redirect_with_flash("/portal", "error", "Sesión expirada", "Ingresa nuevamente a tu tarjeta.")
        try:
            req = repo.create_service_request(
                client_id=client_id,
                service_id=service_id,
                device_info=device_info,
                notes=notes,
            )
        except BusinessError as exc:
            return redirect_with_flash("/portal#servicios-cliente", "error", "Solicitud incompleta", str(exc))

        client = repo.get_client(client_id)
        site_settings = repo.get_site_settings()
        wa_message = (
            f"Hola LoyalSystem, acabo de registrar una solicitud de servicio desde el portal.\n"
            f"• Cliente: {client['full_name'] if client else ''}\n"
            f"• Teléfono: {client['phone'] if client else ''}\n"
            f"• Servicio: {req['service_name']}\n"
            f"• Equipo: {req['device_info'] or 'No especificado'}\n"
            f"• Detalle: {req['notes']}"
        )
        wa_url = build_whatsapp_url(site_settings.get("lab_whatsapp", ""), wa_message)

        # Envío opcional automático si el laboratorio configuró un webhook (n8n / Make / Evolution API)
        webhook_url = (site_settings.get("whatsapp_webhook_url") or "").strip()
        if webhook_url:
            try:
                httpx.post(
                    webhook_url,
                    json={
                        "event": "service_request.created",
                        "request_id": req["id"],
                        "client_name": client["full_name"] if client else "",
                        "client_phone": client["phone"] if client else "",
                        "service_name": req["service_name"],
                        "device_info": req["device_info"],
                        "notes": req["notes"],
                        "lab_whatsapp": site_settings.get("lab_whatsapp", ""),
                        "message": wa_message,
                    },
                    timeout=3.0,
                )
            except Exception:
                pass

        resp = redirect_with_flash(
            "/portal#mi-historial",
            "success",
            "Solicitud enviada al laboratorio",
            f"Recibimos tu solicitud de {req['service_name']}. Puedes avisarnos de inmediato por WhatsApp.",
        )
        if wa_url:
            wa_token = sign_payload(
                {
                    "wa_url": wa_url,
                    "service_name": req["service_name"],
                    "device_info": req["device_info"],
                },
                active_cfg.secret_key,
                max_age_seconds=300,
            )
            resp.set_cookie(
                WA_NOTIFY_COOKIE,
                wa_token,
                httponly=True,
                samesite="lax",
                secure=active_cfg.is_production,
                max_age=300,
                path="/",
            )
        return resp

    # ==================================================================
    # AUTENTICACIÓN DEL LABORATORIO (ADMIN)
    # ==================================================================
    @app.get("/admin/login", response_class=HTMLResponse)
    def admin_login_page(request: Request, next: str = "/admin") -> Response:
        if get_admin_session(request):
            return RedirectResponse(url=_safe_redirect_path(next, "/admin"), status_code=302)
        return render(
            request,
            "admin/login.html",
            {
                "next_url": _safe_redirect_path(next, "/admin"),
                "is_dev": not active_cfg.is_production,
            },
        )

    @app.post("/admin/login")
    def admin_login_submit(
        username: str = Form(...),
        password: str = Form(...),
        next_url: str = Form("/admin"),
    ) -> RedirectResponse:
        admin = repo.authenticate_admin(username, password)
        if not admin:
            return redirect_with_flash(
                "/admin/login",
                "error",
                "Credenciales incorrectas",
                "Verifica tu usuario y contraseña de laboratorio.",
            )
        target = _safe_redirect_path(next_url, "/admin")
        resp = redirect_with_flash(
            target,
            "success",
            "Sesión iniciada",
            f"Bienvenido al panel técnico, {admin['full_name']}.",
        )
        token = sign_payload(admin, active_cfg.secret_key, max_age_seconds=86400 * 7)
        resp.set_cookie(
            ADMIN_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=active_cfg.is_production,
            max_age=86400 * 7,
            path="/",
        )
        return resp

    @app.post("/admin/logout")
    def admin_logout() -> RedirectResponse:
        resp = redirect_with_flash("/admin/login", "info", "Sesión cerrada", "Has salido del Panel del Laboratorio.")
        resp.delete_cookie(ADMIN_COOKIE, path="/")
        return resp

    def require_admin(request: Request) -> dict[str, Any] | RedirectResponse:
        admin = get_admin_session(request)
        if not admin:
            next_path = request.url.path
            return RedirectResponse(url=f"/admin/login?next={next_path}", status_code=303)
        return admin

    # ==================================================================
    # PANEL DEL LABORATORIO (RUTAS PROTEGIDAS)
    # ==================================================================
    @app.get("/admin", response_class=HTMLResponse)
    def admin_dashboard(request: Request) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        ctx = admin_shared_context(admin, "dashboard", "Panel General")
        ctx.update(
            {
                "metrics": repo.get_dashboard_metrics(),
                "top_clients": repo.list_top_clients(5),
                "recent_transactions": repo.list_recent_transactions(6),
                "active_requests": repo.list_active_requests(),
                "pending_vouchers": repo.list_pending_vouchers(),
            }
        )
        return render(request, "admin/dashboard.html", ctx)

    @app.get("/admin/clients", response_class=HTMLResponse)
    def admin_clients(
        request: Request,
        q: str = Query(""),
        client_type: str = Query("Todos"),
        sort: str = Query("recent"),
        page: int = Query(1, ge=1),
    ) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        listing = repo.list_clients(search=q, client_type=client_type, sort=sort, page=page, per_page=12)
        ctx = admin_shared_context(admin, "clients", "Clientes")
        ctx.update(
            {
                "listing": listing,
                "search_query": q,
                "client_type_filter": client_type,
                "sort_by": sort,
                "filter_options": ("Todos", *CLIENT_TYPES),
            }
        )
        return render(request, "admin/clients.html", ctx)

    @app.get("/admin/clients/{client_id}", response_class=HTMLResponse)
    def admin_client_detail(request: Request, client_id: str) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        client = repo.get_client(client_id)
        if not client:
            return redirect_with_flash("/admin/clients", "error", "Cliente no encontrado", "El perfil solicitado no existe.")

        ctx = admin_shared_context(admin, "clients", f"Clientes / {client['full_name']}")
        ctx.update(
            {
                "client": client,
                "transactions": repo.list_client_transactions(client_id),
                "client_requests": repo.list_client_requests(client_id),
            }
        )
        return render(request, "admin/client_detail.html", ctx)

    @app.post("/admin/clients")
    def admin_create_client(
        request: Request,
        full_name: str = Form(...),
        phone: str = Form(...),
        email_or_doc: str = Form(""),
        client_type: str = Form("Particular"),
        notes: str = Form(""),
        initial_points: int = Form(0),
        return_to: str = Form("/admin/clients"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            client = repo.create_client(
                full_name=full_name,
                phone=phone,
                email_or_doc=email_or_doc,
                client_type=client_type,
                notes=notes,
                initial_points=initial_points,
                created_by=admin["username"],
            )
        except BusinessError as exc:
            return redirect_with_flash(_safe_redirect_path(return_to, "/admin/clients"), "error", "No se pudo registrar el cliente", str(exc))

        pts_note = f" con {format_number(initial_points)} pts iniciales" if initial_points > 0 else ""
        return redirect_with_flash(
            f"/admin/clients/{client['id']}",
            "success",
            "Cliente registrado con éxito",
            f"{client['full_name']} fue añadido al directorio{pts_note}.",
        )

    @app.post("/admin/clients/{client_id}/update")
    def admin_update_client(
        request: Request,
        client_id: str,
        full_name: str = Form(...),
        phone: str = Form(...),
        email_or_doc: str = Form(""),
        client_type: str = Form("Particular"),
        notes: str = Form(""),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            client = repo.update_client(
                client_id,
                full_name=full_name,
                phone=phone,
                email_or_doc=email_or_doc,
                client_type=client_type,
                notes=notes,
            )
        except BusinessError as exc:
            return redirect_with_flash(f"/admin/clients/{client_id}", "error", "Error al actualizar", str(exc))

        return redirect_with_flash(
            f"/admin/clients/{client_id}",
            "success",
            "Cliente actualizado",
            f"Se guardaron los cambios de {client['full_name']}.",
        )

    @app.post("/admin/clients/{client_id}/delete")
    def admin_delete_client(request: Request, client_id: str) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            deleted = repo.delete_client(client_id)
        except BusinessError as exc:
            return redirect_with_flash("/admin/clients", "error", "No se pudo eliminar", str(exc))

        return redirect_with_flash(
            "/admin/clients",
            "info",
            "Cliente eliminado",
            f"Se retiró el perfil de {deleted['full_name']} junto con su historial y solicitudes.",
        )

    @app.post("/admin/services/record")
    def admin_record_service(
        request: Request,
        client_id: str = Form(...),
        service_id: str = Form(...),
        amount_cop: int = Form(0),
        points_to_add: int = Form(...),
        device_info: str = Form(""),
        reason: str = Form(...),
        request_id: str = Form(""),
        return_to: str = Form("/admin"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        target = _safe_redirect_path(return_to, "/admin")
        try:
            result = repo.record_service(
                client_id=client_id,
                service_id=service_id,
                amount_cop=amount_cop,
                points_to_add=points_to_add,
                device_info=device_info,
                reason=reason,
                request_id=request_id.strip() or None,
                created_by=admin["username"],
            )
        except BusinessError as exc:
            return redirect_with_flash(target, "error", "No se pudo registrar el servicio", str(exc))

        return redirect_with_flash(
            target,
            "success",
            f"+{format_number(result['points_added'])} puntos acreditados",
            f"{result['client_name']} ahora tiene {format_number(result['new_balance'])} pts ({result['service_name']}).",
        )

    @app.post("/admin/points/redeem")
    def admin_redeem_points(
        request: Request,
        client_id: str = Form(...),
        reward_id: str = Form("custom"),
        points_to_redeem: int = Form(...),
        reason: str = Form(...),
        return_to: str = Form("/admin"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        target = _safe_redirect_path(return_to, "/admin")
        reward_title = "Canje de Puntos LoyalSystem"
        if reward_id and reward_id != "custom":
            rew = repo.get_reward(reward_id)
            if rew:
                reward_title = f"Canje: {rew['title']}"

        try:
            result = repo.redeem_points(
                client_id=client_id,
                points_to_redeem=points_to_redeem,
                reward_title=reward_title,
                reason=reason,
                from_portal=False,
                created_by=admin["username"],
            )
        except BusinessError as exc:
            return redirect_with_flash(target, "error", "Canje rechazado", str(exc))

        return redirect_with_flash(
            target,
            "success",
            f"Canje de {format_number(result['points_redeemed'])} pts aplicado ({result['voucher_code']})",
            f"Nuevo saldo de {result['client_name']}: {format_number(result['new_balance'])} pts.",
        )

    @app.post("/admin/points/adjust")
    def admin_adjust_points(
        request: Request,
        client_id: str = Form(...),
        delta: int = Form(...),
        reason: str = Form(...),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            result = repo.adjust_points(
                client_id=client_id,
                delta=delta,
                reason=reason,
                created_by=admin["username"],
            )
        except BusinessError as exc:
            return redirect_with_flash(f"/admin/clients/{client_id}", "error", "Ajuste rechazado", str(exc))

        sign = "+" if result["delta"] > 0 else ""
        return redirect_with_flash(
            f"/admin/clients/{client_id}",
            "info",
            f"Ajuste auditable aplicado ({sign}{format_number(result['delta'])} pts)",
            f"Nuevo saldo de {result['client_name']}: {format_number(result['new_balance'])} pts.",
        )

    @app.post("/admin/requests/{request_id}/status")
    def admin_update_request_status(
        request: Request,
        request_id: str,
        status: str = Form(...),
        return_to: str = Form("/admin"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        target = _safe_redirect_path(return_to, "/admin")
        try:
            req = repo.update_request_status(request_id, status)
        except BusinessError as exc:
            return redirect_with_flash(target, "error", "No se pudo actualizar la solicitud", str(exc))

        client = repo.get_client(req["client_id"])
        wa_url = ""
        wa_message = ""
        if client:
            wa_message = build_status_whatsapp_message(
                client["full_name"],
                req["service_name"],
                req.get("device_info", ""),
                status,
            )
            wa_url = build_whatsapp_url(client["phone"], wa_message)

            # Envío automático opcional si el laboratorio configuró un webhook
            site_settings = repo.get_site_settings()
            webhook_url = (site_settings.get("whatsapp_webhook_url") or "").strip()
            if webhook_url:
                try:
                    httpx.post(
                        webhook_url,
                        json={
                            "event": "service_request.status_updated",
                            "request_id": req["id"],
                            "client_name": client["full_name"],
                            "client_phone": client["phone"],
                            "service_name": req["service_name"],
                            "device_info": req.get("device_info", ""),
                            "status": status,
                            "message": wa_message,
                        },
                        timeout=3.0,
                    )
                except Exception:
                    pass

        resp = redirect_with_flash(
            target,
            "success",
            "Estado de solicitud actualizado",
            f"{req['service_name']} pasó a estado «{status}».",
        )
        if client and wa_url:
            token = sign_payload(
                {
                    "client_name": client["full_name"],
                    "client_phone": client["phone"],
                    "service_name": req["service_name"],
                    "status": status,
                    "wa_url": wa_url,
                },
                active_cfg.secret_key,
                max_age_seconds=300,
            )
            resp.set_cookie(
                ADMIN_WA_COOKIE,
                token,
                httponly=True,
                samesite="lax",
                secure=active_cfg.is_production,
                max_age=300,
                path="/",
            )
        return resp

    @app.post("/admin/vouchers/{tx_id}/deliver")
    def admin_deliver_voucher(
        request: Request,
        tx_id: str,
        return_to: str = Form("/admin"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        target = _safe_redirect_path(return_to, "/admin")
        try:
            tx = repo.mark_voucher_delivered(tx_id)
        except BusinessError as exc:
            return redirect_with_flash(target, "error", "Comprobante no encontrado", str(exc))

        return redirect_with_flash(
            target,
            "success",
            f"Comprobante {tx['voucher_code']} entregado",
            f"Se marcó como entregado el beneficio de {tx['client_name']}.",
        )

    # ------------------------------------------------------------------
    # Catálogo Editable de Servicios y Recompensas
    # ------------------------------------------------------------------
    @app.get("/admin/catalog", response_class=HTMLResponse)
    def admin_catalog(request: Request) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        products_dir = BASE_DIR / "static" / "img" / "products"
        ctx = admin_shared_context(admin, "services", "Catálogo de Servicios")
        ctx.update(
            {
                "all_services": repo.list_services(active_only=False),
                "all_rewards": repo.list_rewards(active_only=False),
                "all_products": repo.list_products(active_only=False),
                "project_product_images": _list_project_product_images(products_dir),
            }
        )
        return render(request, "admin/catalog.html", ctx)

    @app.post("/admin/catalog/services")
    def admin_save_service(
        request: Request,
        service_id: str = Form(""),
        name: str = Form(...),
        short_name: str = Form(""),
        description: str = Form(""),
        base_points: int = Form(100),
        suggested_price: int = Form(0),
        highlights_text: str = Form(""),
        warranty_note: str = Form(""),
        icon_key: str = Form("wrench"),
        is_active: str = Form("1"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        highlights = [line.strip() for line in highlights_text.splitlines() if line.strip()]
        try:
            repo.save_service(
                service_id=service_id.strip() or None,
                name=name,
                short_name=short_name,
                description=description,
                base_points=base_points,
                suggested_price=suggested_price,
                highlights=highlights,
                warranty_note=warranty_note,
                icon_key=icon_key,
                is_active=is_active in ("1", "true", "on"),
            )
        except BusinessError as exc:
            return redirect_with_flash("/admin/catalog", "error", "Error al guardar servicio", str(exc))

        action = "actualizado" if service_id.strip() else "creado"
        return redirect_with_flash("/admin/catalog", "success", f"Servicio {action}", f"«{name.strip()}» guardado en el catálogo.")

    @app.post("/admin/catalog/rewards")
    def admin_save_reward(
        request: Request,
        reward_id: str = Form(""),
        title: str = Form(...),
        description: str = Form(""),
        points_cost: int = Form(100),
        is_active: str = Form("1"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            repo.save_reward(
                reward_id=reward_id.strip() or None,
                title=title,
                description=description,
                points_cost=points_cost,
                is_active=is_active in ("1", "true", "on"),
            )
        except BusinessError as exc:
            return redirect_with_flash("/admin/catalog", "error", "Error al guardar recompensa", str(exc))

        action = "actualizada" if reward_id.strip() else "creada"
        return redirect_with_flash("/admin/catalog", "success", f"Recompensa {action}", f"«{title.strip()}» guardada correctamente.")

    @app.post("/admin/catalog/products")
    async def admin_save_product(
        request: Request,
        product_id: str = Form(""),
        title: str = Form(...),
        badge_text: str = Form("EQUIPO EN VENTA · VERIFICADO"),
        description: str = Form(""),
        specs: str = Form(""),
        price_cop: int = Form(0),
        points_bonus: int = Form(500),
        image_url: str = Form(""),
        folder_image: str = Form(""),
        image_file: UploadFile | None = File(None),
        is_featured_popup: str = Form("0"),
        is_active: str = Form("1"),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        # Determinar la URL inicial (carpeta predeterminada o URL manual)
        chosen_image_url = image_url.strip()
        clean_folder_img = folder_image.strip()
        if clean_folder_img:
            safe_name = Path(clean_folder_img).name
            if safe_name and Path(safe_name).suffix.lower() in ALLOWED_IMAGE_EXTS:
                chosen_image_url = f"/static/img/products/{safe_name}"

        uploaded_bytes = b""
        detected_img: tuple[str, str] | None = None
        if image_file and image_file.filename:
            uploaded_bytes = await image_file.read()
            if len(uploaded_bytes) > 0:
                if len(uploaded_bytes) > MAX_PRODUCT_IMAGE_BYTES:
                    return redirect_with_flash(
                        "/admin/catalog",
                        "error",
                        "Imagen demasiado pesada",
                        "La imagen no debe superar 1.5 MB (usa JPG, PNG o WebP).",
                    )
                detected_img = _detect_image_type(uploaded_bytes)
                if not detected_img:
                    return redirect_with_flash(
                        "/admin/catalog",
                        "error",
                        "Formato de imagen no permitido",
                        "Solo se aceptan imágenes reales en formato JPG, PNG o WebP.",
                    )

        try:
            saved_id = repo.save_product(
                product_id=product_id.strip() or None,
                title=title,
                badge_text=badge_text,
                description=description,
                specs=specs,
                price_cop=price_cop,
                points_bonus=points_bonus,
                image_url=chosen_image_url,
                is_featured_popup=is_featured_popup in ("1", "true", "on"),
                is_active=is_active in ("1", "true", "on"),
            )

            if uploaded_bytes and detected_img:
                content_type, ext = detected_img
                # 1. Guardar en BD (SQLite / Turso) para que funcione siempre incluso en Vercel
                repo.save_product_image(saved_id, content_type, uploaded_bytes)
                # 2. En desarrollo local (fuera de Vercel), guardar copia en static/img/products/
                if not os.getenv("VERCEL"):
                    try:
                        products_dir = BASE_DIR / "static" / "img" / "products"
                        products_dir.mkdir(parents=True, exist_ok=True)
                        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:32] or saved_id
                        local_copy = products_dir / f"{slug}-{saved_id[-6:]}{ext}"
                        local_copy.write_bytes(uploaded_bytes)
                    except OSError:
                        pass
        except BusinessError as exc:
            return redirect_with_flash("/admin/catalog", "error", "Error al guardar producto", str(exc))

        action = "actualizado" if product_id.strip() else "publicado"
        return redirect_with_flash(
            "/admin/catalog",
            "success",
            f"Producto {action}",
            f"«{title.strip()}» guardado correctamente.",
        )

    @app.get("/media/products/{product_id}")
    def serve_product_image(product_id: str) -> Response:
        img = repo.get_product_image(product_id)
        if not img:
            return Response(status_code=404)
        content_type, raw_bytes = img
        return Response(
            content=raw_bytes,
            media_type=content_type,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.post("/admin/catalog/products/{product_id}/delete")
    def admin_delete_product(request: Request, product_id: str) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            deleted = repo.delete_product(product_id)
        except BusinessError as exc:
            return redirect_with_flash("/admin/catalog", "error", "No se pudo eliminar", str(exc))

        return redirect_with_flash(
            "/admin/catalog",
            "info",
            "Producto eliminado",
            f"Se retiró «{deleted['title']}» del listado de productos en venta.",
        )

    @app.post("/admin/site-settings")
    def admin_update_site_settings(
        request: Request,
        lab_whatsapp: str = Form(...),
        whatsapp_webhook_url: str = Form(""),
        instagram_url: str = Form(""),
        facebook_url: str = Form(""),
        tiktok_url: str = Form(""),
        youtube_url: str = Form(""),
        address_text: str = Form(""),
        schedule_text: str = Form(""),
    ) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            repo.update_site_settings(
                lab_whatsapp=lab_whatsapp,
                whatsapp_webhook_url=whatsapp_webhook_url,
                instagram_url=instagram_url,
                facebook_url=facebook_url,
                tiktok_url=tiktok_url,
                youtube_url=youtube_url,
                address_text=address_text,
                schedule_text=schedule_text,
            )
        except BusinessError as exc:
            return redirect_with_flash("/admin/backup", "error", "Error en configuración", str(exc))

        return redirect_with_flash(
            "/admin/backup",
            "success",
            "WhatsApp y redes sociales guardados",
            "Los cambios ya están visibles en el Portal del Cliente y en las alertas.",
        )

    # ------------------------------------------------------------------
    # Historial Global, Reglas y Respaldo (JSON / CSV)
    # ------------------------------------------------------------------
    @app.get("/admin/backup", response_class=HTMLResponse)
    def admin_backup(
        request: Request,
        q: str = Query(""),
        tx_type: str = Query("all"),
        page: int = Query(1, ge=1),
    ) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        ctx = admin_shared_context(admin, "backup", "Historial y Respaldo")
        ctx.update(
            {
                "metrics": repo.get_dashboard_metrics(),
                "all_services": repo.list_services(active_only=False),
                "tx_listing": repo.list_transactions_paginated(search=q, tx_type=tx_type, page=page, per_page=15),
                "tx_search": q,
                "tx_type": tx_type,
            }
        )
        return render(request, "admin/backup.html", ctx)

    @app.post("/admin/config")
    async def admin_update_config(request: Request) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        form = await request.form()
        mode = str(form.get("mode", "hybrid"))
        try:
            amount_per_point = int(str(form.get("amount_per_point", "1000")))
        except ValueError:
            return redirect_with_flash("/admin/backup", "error", "Valor inválido", "La equivalencia por monto debe ser un número entero.")

        base_points: dict[str, int] = {}
        for key, val in form.items():
            if key.startswith("svc_pts_"):
                svc_id = key[len("svc_pts_") :]
                try:
                    base_points[svc_id] = int(str(val))
                except ValueError:
                    pass

        try:
            repo.update_config(mode=mode, amount_per_point=amount_per_point, service_base_points=base_points)
        except BusinessError as exc:
            return redirect_with_flash("/admin/backup", "error", "No se pudieron guardar las reglas", str(exc))

        return redirect_with_flash(
            "/admin/backup",
            "success",
            "Reglas de fidelización guardadas",
            "Los próximos servicios usarán la nueva configuración.",
        )

    @app.get("/admin/export/json")
    def admin_export_json(request: Request) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        payload = repo.export_json_payload()
        date_part = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        content = json.dumps(payload, indent=2, ensure_ascii=False)
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="loyalsystem-respaldo-{date_part}.json"'},
        )

    @app.get("/admin/export/csv")
    def admin_export_csv(request: Request) -> Response:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        date_part = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        csv_text = repo.export_transactions_csv()
        return Response(
            content=csv_text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="loyalsystem-bitacora-{date_part}.csv"'},
        )

    @app.post("/admin/import/json")
    async def admin_import_json(request: Request, backup_file: UploadFile = File(...)) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        try:
            raw_bytes = await backup_file.read()
            if len(raw_bytes) > 5 * 1024 * 1024:
                raise ValueError("El archivo supera el límite permitido de 5 MB.")
            counts = repo.import_json_payload(raw_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, DatabaseError) as exc:
            return redirect_with_flash("/admin/backup", "error", "No se pudo importar el respaldo", str(exc))

        return redirect_with_flash(
            "/admin/backup",
            "success",
            "Respaldo restaurado correctamente",
            f"Se cargaron {counts['clients']} clientes, {counts['transactions']} movimientos y {counts['requests']} solicitudes.",
        )

    @app.post("/admin/reset-seed")
    def admin_reset_seed(request: Request) -> RedirectResponse:
        admin = require_admin(request)
        if isinstance(admin, RedirectResponse):
            return admin

        repo.reset_seed_data()
        return redirect_with_flash(
            "/admin/backup",
            "info",
            "Datos de ejemplo restaurados",
            "Se cargaron los 4 clientes, 7 movimientos consistentes y el catálogo oficial.",
        )

    # ==================================================================
    # ENDPOINTS API AUXILIARES
    # ==================================================================
    @app.get("/api/health")
    def api_health() -> JSONResponse:
        metrics = repo.get_dashboard_metrics()
        return JSONResponse(
            {
                "status": "ok",
                "backend": active_db.backend_name,
                "clients": metrics["total_clients"],
                "active_points": metrics["total_points_active"],
            }
        )

    @app.get("/api/calculate-points")
    def api_calculate_points(service_id: str, amount_cop: int = 0) -> JSONResponse:
        svc = repo.get_service(service_id)
        cfg = repo.get_config()
        base_pts = int(svc["base_points"]) if svc else 100
        suggested = calculate_suggested_points(base_pts, amount_cop, cfg["mode"], cfg["amount_per_point"])
        return JSONResponse({"suggested_points": suggested, "base_points": base_pts, "mode": cfg["mode"]})

    @app.get("/api/admin/alerts")
    def api_admin_alerts(request: Request) -> JSONResponse:
        if not get_admin_session(request):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(repo.get_admin_alerts_summary())

    return app


app = create_app()
