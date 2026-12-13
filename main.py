"""ASGI entrypoint exposing the FastAPI application."""

from app.main import app, create_app

__all__ = ["app", "create_app"]
