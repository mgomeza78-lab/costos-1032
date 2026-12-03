# -*- coding: utf-8 -*-
"""La sesión es una cookie firmada (sin estado en el servidor): sobrevive a un reinicio del proceso
siempre que APP_SECRET_KEY sea la misma. Con otra clave (p. ej. si en Render no está definida y
cambia entre despliegues) la cookie deja de ser válida y se pide iniciar sesión otra vez."""
import importlib
import re
import sys
from starlette.testclient import TestClient
import config
import main

_fail = []


def check(c, d):
    print(("  OK  " if c else "FALLA ") + d)
    if not c:
        _fail.append(d)


c = TestClient(main.app)
m = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/login").text)
c.post("/login", data={"email": "mgomeza78@gmail.com", "password": config.SEED_PASSWORD,
                       "csrf": m.group(1) if m else ""}, follow_redirects=False)
cookie = c.cookies.get("sesion")
check(bool(cookie), "inicio de sesión: cookie «sesion» emitida")

print("== Reinicio con la MISMA clave ==")
importlib.reload(main)                       # nueva instancia de la app (equivale a reiniciar)
c2 = TestClient(main.app)
c2.cookies.set("sesion", cookie)
r = c2.get("/panel", follow_redirects=False)
check(r.status_code == 200, f"la sesión sigue activa tras el reinicio ({r.status_code})")

print("== Reinicio con OTRA clave ==")
viejo = config.SECRET_KEY
config.SECRET_KEY = viejo + "-otra"
importlib.reload(main)
c3 = TestClient(main.app)
c3.cookies.set("sesion", cookie)
r = c3.get("/panel", follow_redirects=False)
check(r.status_code in (302, 303) and "/login" in r.headers.get("location", ""),
      "con otra clave la cookie ya no vale (por eso APP_SECRET_KEY debe ser fija en Render)")
config.SECRET_KEY = viejo
importlib.reload(main)

print("\n" + ("TODAS LAS PRUEBAS DE SESIÓN PASARON" if not _fail else f"FALLARON {len(_fail)}: {_fail}"))
sys.exit(1 if _fail else 0)
