"""
📄 ARCHIVO: backend/main.py
"""
import logging, os, sys
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

for _lib in ["sqlalchemy", "sqlalchemy.engine", "sqlalchemy.engine.Engine",
             "sqlalchemy.pool", "sqlalchemy.dialects", "sqlalchemy.orm",
             "watchfiles", "httpcore", "httpx", "chromadb", "groq",
             "asyncio", "uvicorn.access",
             "multipart", "starlette", "passlib"]:
    logging.getLogger(_lib).setLevel(logging.CRITICAL)
logging.basicConfig(level=logging.CRITICAL)

CYAN="\033[36m"; GREEN="\033[32m"; YELLOW="\033[33m"; RED="\033[31m"
GREY="\033[90m"; BOLD="\033[1m"; RESET="\033[0m"

class _Fmt(logging.Formatter):
    _MAP = {logging.DEBUG:(GREY,"·"), logging.INFO:(CYAN,"›"),
            logging.WARNING:(YELLOW,"⚠"), logging.ERROR:(RED,"✗")}
    def format(self, r):
        c, ic = self._MAP.get(r.levelno, (GREY,"·"))
        return f"{c}  {ic}  {r.getMessage()}{RESET}"

_h = logging.StreamHandler(sys.stdout)
_h.setFormatter(_Fmt())
log = logging.getLogger("mall_bot")
log.setLevel(logging.INFO); log.addHandler(_h); log.propagate = False
# Los avisos y ERRORES de Any 2.0 y del envío por WhatsApp SÍ deben verse en Railway. Antes el registro general
# estaba en CRITICAL y se tragaba todo: si Meta rechazaba una respuesta o Any fallaba, no quedaba rastro (10/11/2026).
for _nombre, _nivel in (("any", logging.WARNING), ("services", logging.WARNING), ("routers", logging.WARNING),
                        ("any.trafico", logging.INFO)):
    _lg = logging.getLogger(_nombre)
    _lg.setLevel(_nivel)
    if _nombre != "any.trafico":
        _lg.addHandler(_h); _lg.propagate = False

from config import get_settings
from models.database import create_tables, get_db, SessionLocal
from models import conversation, store, event, user_profile, order, user, conversation_flag, knowledge, zone, zone_scan, mall_info, info_point, delivery_transfer, raffle, delivery_management, store_photo, entity_photo, promotion_shown, marketing, cine_funcion, orchestrator_trace, sync_estado, mensaje_entrante
from services import orchestrator_switch  # registra la tabla orchestrator_config
from services import proteccion_datos  # registra la tabla aviso_privacidad_mostrado
from routers import webhook
from routers.api    import router as api_router
from routers.orders import router as orders_router
from routers.auth   import router as auth_router
from routers.uploads import router as uploads_router
from services.rag   import load_stores_to_rag
from services.analytics import get_weekly_summary
from services.auth  import create_default_admin

settings = get_settings()

_SKIP = {"/health", "/favicon.ico", "/"}
_SKIP_PFX = ("/_next", "/static", "/docs", "/openapi")
_SC = {2: GREEN, 3: CYAN, 4: YELLOW, 5: RED}

async def _log_req(request: Request, call_next):
    path = request.url.path

    # ── SEGURIDAD: rate limiting (anti-ataques de muchas peticiones) ──
    try:
        from services.seguridad import esta_limitado, respuesta_muchas_peticiones
        if esta_limitado(request):
            return respuesta_muchas_peticiones()
    except Exception:
        pass  # si algo falla en la seguridad, no tumbamos el servicio

    if path in _SKIP or any(path.startswith(p) for p in _SKIP_PFX):
        return await call_next(request)
    resp = await call_next(request)
    sc   = resp.status_code
    col  = _SC.get(sc // 100, GREY)
    qs   = f"?{request.url.query}" if request.url.query else ""
    print(f"  {col}{sc}{RESET}  {GREY}{request.method:<6}{RESET}  {path}{qs}")
    return resp

@asynccontextmanager
async def lifespan(app: FastAPI):
    sep = f"{GREY}  {'─'*46}{RESET}"
    print(f"\n{BOLD}{CYAN}  🛍️  {settings.APP_NAME}{RESET}")
    print(sep)
    try:
        create_tables()
        print(f"{GREEN}  ✓  Base de datos lista{RESET}", flush=True)
    except Exception:
        # Antes este error se tragaba (uvicorn.error está en CRITICAL) y el servidor moría sin decir nada.
        # Las tablas ya existen en Railway: se muestra el error completo y se sigue arrancando.
        import traceback
        print(f"{RED}  ✗  Error preparando la base de datos (se sigue arrancando):{RESET}", flush=True)
        traceback.print_exc(file=sys.stdout)
        sys.stdout.flush()
    db = SessionLocal()
    try:
        create_default_admin(db)
        load_stores_to_rag(db)
        print(f"{GREEN}  ✓  RAG cargado{RESET}")
    except Exception as e:
        print(f"{YELLOW}  ⚠  RAG no cargó: {e}{RESET}")
    finally:
        db.close()
    print(sep)
    print(f"  {CYAN}🌐  Backend{RESET}  →  http://localhost:8000")
    print(f"  {CYAN}📊  Panel{RESET}    →  http://localhost:3000")
    print(f"  {CYAN}📖  Docs{RESET}     →  http://localhost:8000/docs")
    print(f"{sep}\n")

    # ── SINCRONIZADOR AUTOMÁTICO (web del mall + Cinelandia) ───────
    # Corre en segundo plano todos los días de madrugada (SYNC_HORA, por
    # defecto 3:00 am hora Colombia). Si algo falla,
    # solo lo registra — nunca tumba el servidor. Se puede apagar con
    # SYNC_AUTOMATICO=0 y lanzar a mano desde el panel (/sync/ahora).
    import asyncio, os
    tarea_sync = tarea_cine = None
    if os.environ.get("SYNC_AUTOMATICO", "1") != "0":
        async def _loop_sync():
            from services.sincronizador import ejecutar_sincronizacion
            from datetime import datetime as _dt, timedelta as _td, timezone as _tz
            # Antes corría 90 s después de cada arranque y cada 24 h desde ahí: caía en horas de atención
            # y, mientras reindexaba, Any respondía lento. Ahora corre de madrugada (SYNC_HORA, hora Colombia).
            hora = int(os.environ.get("SYNC_HORA", "3"))
            col = _tz(_td(hours=-5))
            while True:
                ahora = _dt.now(col)
                prox = ahora.replace(hour=hora, minute=0, second=0, microsecond=0)
                if prox <= ahora:
                    prox += _td(days=1)
                await asyncio.sleep((prox - ahora).total_seconds())
                dbs = SessionLocal()
                try:
                    await ejecutar_sincronizacion(dbs)
                except Exception as e:
                    print(f"{YELLOW}  ⚠  Sincronización web falló: {e}{RESET}")
                finally:
                    dbs.close()
                await asyncio.sleep(60)
        tarea_sync = asyncio.create_task(_loop_sync())
        print(f"{GREEN}  ✓  Sincronizador web programado (todos los días a las {os.environ.get('SYNC_HORA', '3')}:00, hora Colombia){RESET}")

        # Cartelera de Cinelandia siempre al día: además de la sincronización de las 3 am, se revisa SOLO el cine
        # cada 2 horas entre 7 am y 10 pm (y a los 3 minutos de arrancar). Es liviano
        # (unas pocas páginas, sin reindexar). Además Any no muestra horarios que no sean de hoy (flujos/cine.py).
        async def _loop_cine():
            from services.sincronizador import sincronizar_cine
            from any.conocimiento.cine_datos import frescura
            from datetime import datetime as _dt, timedelta as _td, timezone as _tz
            col = _tz(_td(hours=-5))
            await asyncio.sleep(180)
            while True:
                ahora = _dt.now(col)
                if 7 <= ahora.hour < 22:
                    dbs = SessionLocal()
                    try:
                        # 01/12: siempre, no solo cuando no es de hoy. Así un cambio que el cine haga en el día (o una
                        # corrección del lector) llega solo, sin que nadie oprima «Sincronizar web». Si la página falla
                        # o viene vacía, se conserva la cartelera anterior.
                        r = await sincronizar_cine(dbs)
                        print(f"  🎬  Cartelera revisada: {r.get('peliculas', 0)} películas {r.get('errores') or ''} "
                              f"(antes: {frescura(dbs, ahora)} días)")
                    except Exception as e:
                        print(f"{YELLOW}  ⚠  Reintento de cartelera falló: {e}{RESET}")
                    finally:
                        dbs.close()
                await asyncio.sleep(2 * 3600)
        tarea_cine = asyncio.create_task(_loop_cine())

    # ── BANDEJA A PRUEBA DE REINICIOS ──────────────────────────────
    # Al arrancar y cada minuto responde los mensajes que quedaron sin respuesta por un reinicio o una
    # caída (10/11/2026: Any «dejó de responder» unos minutos y esos mensajes se perdieron).
    tarea_bandeja = None
    try:
        from services.bandeja import vigilante
        from routers.webhook import process_message
        from any.entrada import atender_recuperable

        async def _responder_guardado(msg: dict):
            # Los de Any 2.0 traen "telefono"; los del bot viejo, "phone_number".
            await (atender_recuperable(msg) if "telefono" in msg else process_message(msg))
        tarea_bandeja = asyncio.create_task(vigilante(_responder_guardado))
        print(f"{GREEN}  ✓  Bandeja de mensajes vigilada (nada se queda sin respuesta){RESET}")
    except Exception as e:
        print(f"{YELLOW}  ⚠  Bandeja no arrancó: {e}{RESET}")

    yield
    if tarea_bandeja:
        tarea_bandeja.cancel()
    if tarea_sync:
        tarea_sync.cancel()
    if tarea_cine:
        tarea_cine.cancel()
    print(f"\n{GREY}  ─  Servidor detenido{RESET}\n")

app = FastAPI(title=settings.APP_NAME, version="3.0.0", lifespan=lifespan,
              docs_url="/docs" if settings.DEBUG else None)

app.middleware("http")(_log_req)

# ── SEGURIDAD: CORS restringido ──────────────────────────────────
# Solo el panel de administración puede llamar a la API desde el
# navegador (antes estaba abierto a cualquier web con "*"). El webhook
# de WhatsApp no usa CORS (lo llama Meta directo, no un navegador), así
# que restringir esto no afecta al bot.
_ORIGENES_PERMITIDOS = [
    "https://extraordinary-elegance-production.up.railway.app",
    "http://localhost:3000",  # para desarrollo local
]
app.add_middleware(CORSMiddleware, allow_origins=_ORIGENES_PERMITIDOS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])


# ── SEGURIDAD: manejo de errores que NO filtra información ─────────
# Si ocurre un error interno inesperado, el cliente recibe un mensaje
# genérico (sin rutas, SQL, versiones ni detalles técnicos que un
# atacante pueda aprovechar). El detalle real solo va a los logs.
from fastapi.responses import JSONResponse as _JSONResponse
from fastapi import Request as _Request

@app.exception_handler(Exception)
async def _error_seguro(request: _Request, exc: Exception):
    logger = logging.getLogger("mall_bot")
    logger.error(f"Error no controlado en {request.url.path}: {exc}", exc_info=True)
    return _JSONResponse(status_code=500, content={"detail": "Ocurrió un error interno. Intenta de nuevo más tarde."})


# ── SEGURIDAD: cabeceras de protección estándar ──────────────────
@app.middleware("http")
async def _cabeceras_seguridad(request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"       # evita adivinar tipos de archivo
    resp.headers["X-Frame-Options"] = "DENY"                  # evita que embeban el panel en un iframe (clickjacking)
    resp.headers["Referrer-Policy"] = "no-referrer"           # no filtra a dónde va el usuario
    resp.headers["X-XSS-Protection"] = "1; mode=block"        # protección básica XSS
    return resp

# Any 2.0 como sistema principal: con ANY_PRINCIPAL=1 en Railway responde Any 2.0 en el mismo /webhook.
# Sin la variable, responde el bot viejo como siempre (volver atrás = quitar la variable).
from any.entrada import es_principal as _any_principal, principal as _any_router_principal
if _any_principal():
    app.include_router(_any_router_principal)
    logging.getLogger("mall_bot").warning("Any 2.0 es el sistema principal: /webhook lo atiende Any 2.0")
app.include_router(webhook.router)
app.include_router(api_router)
app.include_router(orders_router)
app.include_router(auth_router)
app.include_router(uploads_router)
from routers.respaldo import router as respaldo_router
app.include_router(respaldo_router)            # GET /respaldo/excel — respaldo completo en Excel
from routers.verificacion import router as verificacion_router
app.include_router(verificacion_router)        # planilla de verificación de datos (descargar / importar)
app.include_router(__import__("any.entrada", fromlist=["router"]).router)  # Any 2.0 (/any/*)
try:   # Any 3.0 (agente, en prueba con ANY3_NUMEROS): si no carga, Any 2.0 sigue igual
    app.include_router(__import__("any3.rutas", fromlist=["router"]).router)   # /any3/*
except Exception as _e:
    logging.getLogger("any3").error("Any 3.0 no cargó: %r", _e)

static_path = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_path, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_path), name="static")

# Carpeta de imágenes subidas por el panel (Locales, Zonas, Eventos,
# Sorteos, Conocimiento) — vive en el Volume persistente de Railway,
# montado en settings.UPLOAD_DIR, para que no se pierda en cada redeploy.
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR), name="uploads")

@app.get("/")
async def root(): return {"status": "online", "app": settings.APP_NAME}

@app.get("/chat")
async def chat_ui(): return FileResponse(os.path.join(static_path, "chat.html"))

@app.get("/health")
async def health(): return {"status": "healthy"}

@app.get("/analytics/summary")
async def analytics_summary(db: Session = Depends(get_db)):
    return get_weekly_summary(db)

@app.get("/analytics/heatmap")
async def analytics_heatmap(days: int = 7, db: Session = Depends(get_db)):
    from services.analytics import get_hourly_heatmap
    return get_hourly_heatmap(db, days=days)

@app.get("/analytics/top-stores")
async def analytics_top_stores(days: int = 7, db: Session = Depends(get_db)):
    from services.analytics import get_top_stores
    return get_top_stores(db, days=days)

@app.get("/analytics/top-words")
async def analytics_top_words(days: int = 7, db: Session = Depends(get_db)):
    from services.analytics import get_top_words
    return get_top_words(db, days=days)

@app.get("/analytics/categories")
async def analytics_categories(days: int = 7, db: Session = Depends(get_db)):
    from services.analytics import get_top_categories
    return get_top_categories(db, days=days)

@app.get("/analytics/insights")
async def analytics_insights(db: Session = Depends(get_db)):
    """Acciones sugeridas — el motor de recomendaciones sobre los datos reales."""
    from services.analytics import generate_insights
    return generate_insights(db)

@app.post("/run-profiling")
async def run_profiling(db: Session = Depends(get_db)):
    from services.profiling import run_profiling_job
    count = await run_profiling_job(db)
    return {"ok": True, "profiles_updated": count}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000,
                reload=True, log_level="critical", access_log=False)