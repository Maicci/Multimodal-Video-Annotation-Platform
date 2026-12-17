"""Serve only the compiled client and API from one study origin."""

from fastapi.staticfiles import StaticFiles

from app.main import app

app.mount("/", StaticFiles(directory="/workspace/web", html=True), name="web")
