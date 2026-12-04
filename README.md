# LoyalSystem — Plataforma de Fidelización y Laboratorio Técnico

Aplicación web **100 % Python (FastAPI + Jinja2 + Tailwind CSS)** con base de datos **Turso (libSQL sobre HTTP)** para despliegue en **Vercel** y soporte automático de **SQLite local** para desarrollo.

## Características principales

* **Portal del Cliente (`/portal`):** consulta segura por coincidencia exacta de teléfono/correo/documento, tarjeta digital con progreso, canje directo con generación de **código verificable (`LS-XXXXXX`)**, solicitudes de servicio con seguimiento en tiempo real e historial completo.
* **Panel del Laboratorio (`/admin`):** protegido con inicio de sesión administrativo (PBKDF2 + cookies firmadas), KPIs con ingresos registrados, gestión de clientes con búsqueda/filtros/ordenamiento/paginación y enlace directo a **WhatsApp**, validación de comprobantes en mostrador, atención de solicitudes con precarga automática, ajustes auditables de puntos, catálogo editable de servicios y recompensas, respaldo JSON y exportación a **Excel CSV**.
* **Motor dual SQLite / Turso:**
  * Si defines `TURSO_DATABASE_URL` y `TURSO_AUTH_TOKEN`, opera directamente contra **Turso Cloud** mediante su API HTTP `/v2/pipeline` (con transacciones SQL atómicas y sin dependencias nativas).
  * Si están vacías en local, usa automáticamente **SQLite** en `data/loyalsystem.db`.

## Ejecución local

1. Crea y activa un entorno virtual e instala las dependencias:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. (Opcional) Copia `.env.example` a `.env` y ajusta las credenciales o conecta tu base de Turso.
3. Inicia el servidor local:
   ```bash
   python run.py
   ```
4. Abre:
   * Portal del Cliente: `http://127.0.0.1:8000/portal`
   * Panel del Laboratorio: `http://127.0.0.1:8000/admin/login` (por defecto `admin` / `loyalsystem2026` en desarrollo).

## Despliegue en Vercel + Turso (libSQL)

1. Crea una base de datos gratuita en [Turso](https://turso.tech) y obtén:
   * `TURSO_DATABASE_URL` (p. ej. `libsql://loyalsystem-tuusuario.turso.io` o `https://...`)
   * `TURSO_AUTH_TOKEN`
2. Sube este proyecto a GitHub e impórtalo en **Vercel**.
3. En **Settings → Environment Variables** de Vercel, configura:
   * `TURSO_DATABASE_URL`
   * `TURSO_AUTH_TOKEN`
   * `SECRET_KEY` *(cadena larga y aleatoria)*
   * `ADMIN_USERNAME` y `ADMIN_PASSWORD` *(credenciales reales de tu laboratorio)*
   * `APP_ENV=production`
4. Despliega. El esquema de tablas y catálogo inicial se crean automáticamente en la primera petición.

## Pruebas automatizadas

```bash
pip install pytest
pytest -v
```
