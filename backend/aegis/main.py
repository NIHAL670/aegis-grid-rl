"""ASGI entry point: `uvicorn aegis.main:app`."""

from .api.app import create_app

app = create_app()
