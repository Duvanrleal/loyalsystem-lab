"""Punto de entrada ASGI para Vercel (@vercel/python)."""

import os
import sys

# Desactiva la telemetria interna de FastAPI que causa el conflicto en Vercel
os.environ["FASTAPI_ENABLE_TELEMETRY"] = "0"

# Agrega la raiz del proyecto al sys.path para resolver el paquete app
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app

__all__ = ["app"]