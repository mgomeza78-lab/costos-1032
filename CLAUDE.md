# CLAUDE.md — SICTAAA / costos-1032

Plataforma web multiempresa para elaborar **estudios de costos tarifarios de acueducto y alcantarillado** bajo la **Resolución CRA 1032 de 2026** (Colombia). Guía para trabajar este repositorio con Claude Code.

## ⚠️ Lo más importante: dónde vive la app
- El repositorio git es `costos-1032-deploy/` (remote `https://github.com/mgomeza78-lab/costos-1032.git`, rama `main`).
- **La aplicación real y en desarrollo está en `costos-1032/app_1032/`.** Todo el trabajo se hace ahí.
- Los `.py`, `render.yaml` y `requirements.txt` que están en la **raíz del repo son copias VIEJAS (oct-2026) y NO se usan** (la raíz quedó congelada; los commits recientes solo tocan `costos-1032/app_1032/`). No los edites; están pendientes de limpiar.
- Sugerencia: abre Claude Code en la raíz del repo (para que `git` funcione natural) pero **edita siempre dentro de `costos-1032/app_1032/`**.

## Stack
- Backend: **FastAPI** (0.143) + Starlette, servido con **uvicorn**. Render del lado del servidor con **Jinja2** (no hay SPA ni framework JS).
- BD: **PostgreSQL** — en producción **Supabase** (Session Pooler) vía `DB_APP_URL`; en local Postgres (`localhost:5433`, base `estudios_1032`).
- Acceso a datos: **SQLAlchemy 2** + **psycopg 3**.
- Auth: sesión por cookie firmada (`itsdangerous`), contraseñas con `bcrypt`, **MFA TOTP** (`pyotp` + `segno`). RBAC con 4 roles: Administrador, Analista, Empresa, Auditor.
- Aislamiento multiempresa por **Row-Level Security (RLS)** de Postgres: la app conecta como `app_user` (sin privilegio de bypass); el filtro por `empresa_id` lo impone la base, no la aplicación.
- Excel con `openpyxl`. CSS en `static/style.css`.

## Estructura (dentro de `costos-1032/app_1032/`)
- `main.py` — app FastAPI y rutas (archivo grande).
- `db.py` — engine/conexión SQLAlchemy. `config.py` — configuración.
- `security.py`, `rbac.py` — auth, sesión, permisos, MFA.
- `nucleo/` — **núcleo de cálculo validado "al peso"** (reproduce los estudios de Las Ceibas, ESSMAR, amb). Tratar con cuidado: hay tests que fijan esa reproducción.
- `routers/` — routers FastAPI. `catalogos/` — catálogos (DIVIPOLA/municipios, etc.). `despliegue/` — apoyo de despliegue.
- `sql/` — migraciones numeradas `001_…` … `052_…` (+ variantes `_supabase.sql` para RLS en Supabase).
- `templates/` — vistas Jinja2 (`base.html` + ~30 páginas: dashboard, cargar, recalculo, inversiones, ccp, suscriptores, balance, comparacion, metas, subsidios, periodos, aps, usuarios…).
- `seed*.py` — semillas (catálogo + 3 empresas + usuarios + operación + recálculo + inversiones).
- Servicios de dominio `*_service.py` y vistas `*_view.py` (ver glosario y mapa abajo).
- `test_*.py` — suite pytest (~25 archivos).

## Correr en local
- Base de datos: `./inicializar.sh` — crea `estudios_1032`, corre `sql/001..052` (esquema + RLS + hardening + datos) y las semillas. Requiere Postgres local (`DB_HOST`/`DB_PORT`, por defecto `localhost:5433`) con `psql`/`createdb` en el PATH.
- App: `./correr.sh` → uvicorn en http://127.0.0.1:8000 (equivale a `python3 -m uvicorn main:app --host 127.0.0.1 --port 8000`).
- Variables de entorno: `DB_APP_URL` (conexión), `APP_SECRET_KEY`, `APP_ENV`. Las credenciales de Supabase están en `Credenciales supabase.docx` (carpeta SICTAAA). **Nunca commitear secretos.**

## Pruebas
- `python3 -m pytest` desde `costos-1032/app_1032/`. Correr la suite antes de desplegar. Cubre aislamiento/RLS, APS, BCR, CCP/Fap, costos/COC, inversiones, operación, POIR-CMI, recálculo, seguridad, subsidios, territorio, índices, energía/químicos, usuarios, balance, comparación.

## Base de datos y migraciones
- Migraciones = archivos SQL numerados en `sql/`. Para un cambio de esquema: añadir el siguiente `NNN_descripcion.sql`.
- **RLS**: si el cambio afecta políticas RLS, crear también la variante `NNN_..._supabase.sql` (la versión Supabase difiere en el manejo de roles/propietarios).
- No hay migrador automático: en local las aplica `inicializar.sh`; en Supabase se aplican a mano (editor SQL).

## Despliegue (Render)
- Servicio Render `costos-1032` (runtime python, plan free). **Build**: `pip install -r requirements.txt`. **Start**: `uvicorn main:app --host 0.0.0.0 --port $PORT`.
- La app desplegada es la de `costos-1032/app_1032/`; por tanto el **Root Directory del servicio en Render apunta a `costos-1032/app_1032`** (el `render.yaml` de la raíz del repo está obsoleto — confirmarlo en el panel de Render).
- Env en Render: `APP_ENV=prod`, `APP_SECRET_KEY` (autogenerada), `DB_APP_URL` (pooler de Supabase, `sslmode=require`). Los secretos se cargan en el panel, nunca en el repo.
- Flujo: `git commit` → `git push origin main` → Render (auto-deploy o **Manual Deploy** en el panel).

## Convenciones y cuidados
- Código y comentarios en **español**; mantener ese idioma y el estilo existente.
- No romper la reproducción "al peso" del `nucleo/` (validada contra Excel para Las Ceibas/ESSMAR/amb).
- **No commitear secretos** (claves Supabase, `.env`, credenciales).
- Editar siempre `costos-1032/app_1032/`, nunca las copias viejas de la raíz del repo.
- Si en algún momento se edita vía OneDrive: a veces deja la versión vieja en disco pese a reportar "guardado"; verificar contenido antes de commitear. (Trabajando local directo con Claude Code esto deja de ser problema.)

## Glosario de dominio (CRA 1032/2026)
- **Período de inicio** (1 jul – 31 dic 2026) vs **primer año tarifario** (1 ene – 31 dic 2027) y años 1–10.
- Costos económicos de referencia: **CMA** (administración), **CMO** (operación), **CMI** (inversión), **CMICT** (tasas ambientales: TUA y tasa retributiva).
- **BCR / BCR₀** base de capital regulado; **POIR** plan de obras e inversiones regulado (planeado/ejecutado; provisión por no ejecución, Res. 950).
- **CCP** consumo corregido por pérdidas (art. 2.1.2.1.3.3.1, **sin tope**: `CCP = AP − IPUF*·N = (ISUF − IPUF*)·N·12`); **Fap** factor de agua potable; **IPUF\*** pérdidas estándar; `CCP − AF` = pérdidas por encima del estándar.
- **APS** Área de Prestación del Servicio (cálculos por APS vía `cod_dane`; `''` = conjunto/total).
- **688 vs 1032**: `ref688_service` / `comparacion_service` comparan la metodología anterior (Res. CRA 688) con la nueva.
- Empresas cargadas: **Las Ceibas** (Neiva), **amb** (Bucaramanga), **ESSMAR** (Santa Marta), **EMDUPAR** (Valledupar), **Manaure**.

## Mapa de servicios (`costos-1032/app_1032/*.py`)
`aps_service` (APS) · `bcr_service` (BCR₀/BCR + provisión POIR) · `ccp_service` + `ccp_view` (CCP/pérdidas) · `cmict_service` (CMICT/tasas) · `comparacion_service` (688 vs 1032) · `costos_service` + `costo_referencia_view` · `dashboard_service` · `energia_quimicos_service` (CE/CIQ) · `indices_service` (DANE/IPC) · `ingesta` (cargue SUI) · `inversiones_service` (POIR/inversiones) · `lector_balance` + `balance_view` (balance contable) · `metas_service` (metas/estándares) · `nucleo_service` · `operacion_service` (CMO) · `poir_cmi_service` (POIR→CMI) · `recalculo_service` (recálculo tarifario) · `ref688_service` · `subsidios_service` + `subsidios_cargue_service` · `suscriptores_view` · `territorio_service` (DIVIPOLA).

## Estado y próximos pasos
- Último trabajo (nov-2026): **Provisión POIR en Paso 3** (por activo, contra el último POIR, con obras en curso), desglose del **CMI por 4 componentes (Paso 6)** y submenús de POIR 688. Último commit: `5b5c9b6` "Provision".
- Pendientes abiertos (ver docs del proyecto en claude.ai): confirmar contra el PDF si el **CCP tiene piso en AF** para empresas por debajo del estándar; **IANC de alcantarillado** en el motor; cálculo de **costos por APS** (hoy todo agrega al total); limpieza de las copias viejas de la raíz del repo; guardar el salario mínimo diario; formato SSPD del inventario BCR₀.
- "Lo que sigue" está por definir con el equipo.
