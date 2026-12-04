"""Punto de entrada ASGI para Vercel (@vercel/python)."""

import os
import sys

# Agrega la raíz del proyecto al sys.path para resolver el paquete app
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app

__all__ = ["app"]
