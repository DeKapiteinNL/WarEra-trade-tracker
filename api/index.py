"""
Vercel serverless-entrypoint. Vercel draait de FastAPI-app als één functie en
stuurt (via vercel.json) alle routes hierheen.

We zetten de backend-map vooraan op het importpad zodat `from main import app`
en de interne `from api.trades import ...` naar backend/ verwijzen (niet naar deze
top-level api/-map die Vercel voor functies gebruikt).
"""
import os
import sys

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend"))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from main import app  # noqa: E402

# Vercel's @vercel/python pakt de ASGI `app` op.
