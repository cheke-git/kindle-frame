"""Vercel Python Serverless entrypoint exporting the FastAPI app."""

from server.app import app

__all__ = ["app"]
