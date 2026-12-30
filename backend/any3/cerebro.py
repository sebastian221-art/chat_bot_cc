"""
El cerebro: lee el directorio COMPLETO + la conversación y decide qué responde la pregunta (por IDs).
No escribe la respuesta; solo elige. El código valida que cada ID exista (no puede inventar locales).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from any.llm import ErrorLLM

from . import llm
from .directorio import Directorio

ACCIONES = {"locales", "info", "eventos", "sorteos_promos", "cine", "domicilios", "emergencia_queja",
            "administracion", "conversacion", "aclarar", "no_hay"}
PIDE = {"general", "telefono", "ubicacion", "horario", "carta", "instagram", "foto", "precios"}
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _prompt(nombre: str) -> str:
    with open(os.path.join(os.path.dirname(__file__), "prompts", nombre), encoding="utf-8") as f:
        return f.read().strip()


@dataclass
class Eleccion:
    accion: str
    ids: list = field(default_factory=list)
    info_ids: list = field(default_factory=list)
    ids_eventos: list = field(default_factory=list)
    ids_promos: list = field(default_factory=list)
    es_local_concreto: bool = False
    pide: str = "general"
    busqueda: str = ""
    consulta: str = ""
    certeza: str = "alta"
    aclaracion: str = ""
    razon: str = ""
    descartados: list = field(default_factory=list)   # IDs que la IA dio y no existen (para la traza)
    tambien_producto: str = ""                         # el nombre de la tienda también es un producto («Tennis»)
    tambien: list = field(default_factory=list)        # locales que podrían tenerlo pero no lo declaran
    no_hay_tipo: str = ""                              # nombre | producto | dato_mall (27/11, ver harness)

    def dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", [], False)}


def _conversacion(ctx, maximo: int = 8) -> str:
    lineas = []
    for t in ctx.historial[-maximo:]:
        texto = t.texto
        if t.rol != "user":   # sin la novedad del día ni el aviso legal: no son el tema
            texto = "\n".join(l for l in texto.split("\n") if not re.search(r"(?i)de paso|ley 1581", l)).strip()
            texto = re.sub(r"https?://\S+", "[link]", texto)
            if len(texto) > 500:
                texto = texto[:500] + "…"
        lineas.append(("Cliente: " if t.rol == "user" else "Any: ") + texto)
    # Hilo compacto (26/11): lo más viejo del hilo no va completo, solo lo que preguntó el cliente, en una línea
    antes = [t.texto.strip()[:80] for t in ctx.historial[:-maximo] if t.rol == "user" and t.texto.strip()][-4:]
    if antes:
        lineas.insert(0, "(Antes en esta conversación preguntó: " + " · ".join(f"«{a}»" for a in antes) + ")")
    return "\n".join(lineas) or "(es el primer mensaje)"


def _ultimo(ctx, d: Directorio) -> str:
    e = ctx.estado.ultimas_entidades or {}
    partes = []
    ids = e.get("any3_ids") or []
    if ids:
        partes.append("locales mostrados: " + ", ".join(f"{i} {d.nombre(i)}" for i in ids[:12] if i in d.locales))
    for k in ("local", "categoria", "evento", "pelicula", "promo", "sorteo", "servicio"):
        if e.get(k):
            partes.append(f"{k}: {e[k]}")
    if ctx.estado.ultimo_flujo:
        partes.append(f"tema: {ctx.estado.ultimo_flujo}")
    return "; ".join(partes) or "(nada)"


def candidatos(ctx, d: Directorio, maximo: int = 25) -> list[str]:
    """Pistas del buscador por palabras de Any 2.0 (lo que encuentra por lo que cada local declara vender).
    El cerebro las REVISA una por una y busca más: así no se le escapa un local perdido en un directorio largo
    (pasó en el examen con Groq: popsy y ROAD TRIP venden gomitas y no los vio)."""
    try:
        from any.conocimiento.buscador import buscar_locales, seleccionar_relevantes
        res = buscar_locales(ctx.db, ctx.mensaje, incluir_torre=True)
        primero = seleccionar_relevantes(res)
        ctx._any3_seguras = [f"L{r.local.id}" for r in primero if f"L{r.local.id}" in d.locales]
        resto = sorted((r for r in res if r not in primero), key=lambda r: -r.puntaje)
        ids = []
        for r in list(primero) + resto:
            i = f"L{r.local.id}"
            if i in d.locales and i not in ids:
                ids.append(i)
        return ids[:maximo]
    except Exception as e:
        try:
            ctx.db.rollback()
        except Exception:
            pass
        ctx.traza.alerta(f"el buscador de pistas falló: {e}")
        return []


def _parecido(a: str, b: str) -> bool:
    import difflib
    from any.conocimiento.texto import normalizar
    a, b = normalizar(a), normalizar(b)
    return bool(a) and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def repite(ctx) -> bool:
    """¿El mensaje es (casi) igual a uno de los 2 anteriores del cliente? (12/11: «Tennis», «Tennis», «TEENIS»,
    «TENNIS»: cuatro veces lo mismo y la misma respuesta que no le servía)."""
    from datetime import timedelta
    previos = [t for t in ctx.historial if t.rol == "user"][-2:]
    # Solo cuenta si fue hace poco (15/11: «qué películas hay hoy» repetido 20 minutos después, tras una respuesta que
    # SÍ le sirvió, se tomó como queja y Any preguntó en vez de dar la cartelera).
    recientes = [t.texto for t in previos
                 if t.cuando is None or ctx.ahora - (t.cuando if t.cuando.tzinfo else t.cuando.replace(tzinfo=ctx.ahora.tzinfo))
                 <= timedelta(minutes=10)]
    return any(_parecido(ctx.mensaje, p) for p in recientes)


def mensajes(ctx, d: Directorio) -> list[dict]:
    a = ctx.ahora
    fijo = _prompt("cerebro.md") + "\n\n# DIRECTORIO COMPLETO DEL CENTRO COMERCIAL\n" + d.texto
    variable = (f"Hoy es {_DIAS[a.weekday()]} {a.day:02d}/{a.month:02d}/{a.year}, "
                f"{a.strftime('%I:%M %p').lstrip('0').lower()} (hora de Colombia).")
    aviso_repite = ""
    from any.flujos.novedades import es_pregunta_general
    if repite(ctx) and not es_pregunta_general(ctx.mensaje):   # «¿qué hay este mes?» repetido no es otra cosa
        aviso_repite = ("⚠️ EL CLIENTE ESTÁ REPITIENDO lo que ya preguntó: tu respuesta anterior NO le sirvió. "
                        "No repitas la misma interpretación: piensa qué otra cosa quiere decir (p. ej. el NOMBRE de una "
                        "tienda en vez del producto, u otra tienda) o pregunta exactamente qué busca.\n\n")
        ctx.traza.alerta("el cliente repite el mensaje: se le avisa al cerebro que cambie de interpretación")
    pistas = candidatos(ctx, d)
    ctx.traza.paso("pistas_buscador", [f"{i} {d.nombre(i)}" for i in pistas])
    texto_pistas = ("\n".join(f"- {i} {d.nombre(i)}" for i in pistas) if pistas else "(el buscador no encontró nada)")
    usuario = (f"CONVERSACIÓN RECIENTE:\n{_conversacion(ctx)}\n\n"
               f"Lo último que se habló: {_ultimo(ctx, d)}\n\n"
               f"PISTAS DEL BUSCADOR POR PALABRAS (pueden sobrar o faltar: revisa CADA una contra su línea del "
               f"directorio y busca además otros locales que sirvan):\n{texto_pistas}\n\n"
               f"{aviso_repite}MENSAJE NUEVO DEL CLIENTE: {ctx.mensaje}")
    return [{"role": "system", "content": fijo}, {"role": "system", "content": variable},
            {"role": "user", "content": usuario}]


def validar(j: dict, d: Directorio) -> Eleccion:
    accion = str(j.get("accion") or "").strip().lower()
    if accion not in ACCIONES:
        raise ErrorLLM(f"acción desconocida del cerebro: {accion!r}")
    descartados = []

    def ids_de(clave: str, validos: dict) -> list:
        out = []
        for x in j.get(clave) or []:
            x = str(x).strip().upper()
            if x in validos and x not in out:
                out.append(x)
            elif x not in validos:
                descartados.append(x)
        return out
    pide = str(j.get("pide") or "general").strip().lower()
    e = Eleccion(accion=accion, ids=ids_de("ids", d.locales), info_ids=ids_de("info_ids", d.info),
                 ids_eventos=ids_de("ids_eventos", d.eventos),
                 ids_promos=ids_de("ids_promos", {**d.sorteos, **d.promos}),
                 es_local_concreto=bool(j.get("es_local_concreto")), pide=pide if pide in PIDE else "general",
                 busqueda=str(j.get("busqueda") or "").strip()[:80], consulta=str(j.get("consulta") or "").strip()[:300],
                 certeza=str(j.get("certeza") or "alta").strip().lower(), aclaracion=str(j.get("aclaracion") or "").strip(),
                 razon=str(j.get("razon") or "").strip()[:300], descartados=descartados,
                 tambien_producto=str(j.get("tambien_producto") or "").strip()[:60],
                 no_hay_tipo=str(j.get("no_hay_tipo") or "").strip().lower()[:20])
    if e.accion == "locales" and not e.ids:
        e.accion = "info" if e.info_ids else "no_hay"
    if e.accion == "info" and not e.info_ids and e.ids:
        e.accion = "locales"
    if e.accion == "aclarar" and not e.aclaracion:
        e.accion = "conversacion"
    return e


_COMPACTO_HASTA = 0.0      # si el proveedor rechazó el directorio completo por tamaño, se usa el corto un rato


def _es_por_tamano(e: Exception) -> bool:
    t = str(e).lower()
    return any(x in t for x in ("413", "too large", "tokens per minute", "rate_limit", "429", "context_length",
                                "maximum context"))


def modo_directorio() -> str:
    import time
    from . import config
    m = config.directorio_modo()
    if m != "auto":
        return m
    return "compacto" if time.monotonic() < _COMPACTO_HASTA else "completo"


async def _llamar(ctx, d: Directorio, modo: str):
    """Si el modelo devuelve vacío (con Groq pasó: gastó el cupo pensando en listas largas de ropa), se repite
    con más cupo y razonamiento corto."""
    import asyncio
    msgs = mensajes(ctx, d)
    r = None
    # 12/11: «chaqueta de cuero» tardó 33 s (el modelo se quedó pensando). Ahora cada intento tiene tope: si el
    # primero (razonamiento medio) no termina en 12 s, se repite con razonamiento corto (tope 12 s).
    for intento, (razonamiento, cupo, tope) in enumerate((("medium", 6000, 12), ("low", 4000, 12))):
        try:
            r = await asyncio.wait_for(llm.completar(msgs, json_salida=True, temperatura=0, max_tokens=cupo,
                                                     razonamiento=razonamiento, timeout_s=tope), timeout=tope + 1)
        except asyncio.TimeoutError:
            ctx.traza.alerta(f"el cerebro tardó más de {tope} s (razonamiento {razonamiento}): se repite más rápido")
            if intento:
                raise
            continue
        ctx.traza.llm(f"cerebro_{modo}" + ("_reintento" if intento else ""), r)
        if (r.texto or "").strip():
            return r
        ctx.traza.alerta("el cerebro devolvió una respuesta vacía: se repite")
    return r


async def elegir(ctx, d: Directorio) -> Eleccion:
    """Lee el directorio completo. Si el proveedor lo rechaza por tamaño o por límite de tokens por minuto (Groq),
    repite con el directorio corto y lo sigue usando 10 minutos (configurable con ANY3_DIRECTORIO)."""
    import time
    from .directorio import construir
    global _COMPACTO_HASTA
    modo = modo_directorio()
    if modo == "compacto":
        d = construir(ctx.db, d.hoy, compacto=True)
    try:
        r = await _llamar(ctx, d, modo)
    except Exception as e:
        if modo == "compacto" or not _es_por_tamano(e):
            raise
        ctx.traza.alerta(f"el modelo rechazó el directorio completo por tamaño: se usa el corto ({str(e)[:160]})")
        _COMPACTO_HASTA = time.monotonic() + 600
        modo = "compacto"
        r = await _llamar(ctx, construir(ctx.db, d.hoy, compacto=True), modo)
    ctx.traza.paso("directorio", modo)
    e = validar(r.json(), d)
    from any.conocimiento.texto import normalizar as _nz
    if e.tambien_producto and re.search(r"\btennis\b", _nz(ctx.mensaje)) and "italy" not in _nz(ctx.mensaje):
        e.tambien_producto = ""     # 26/11: «tennis» con doble n es SOLO la tienda Tennis (no vende calzado)
    _cine_del_mall(ctx, d, e, _nz)
    _tennis_es_la_tienda(ctx, d, e, _nz)
    _no_hay_pero_nombra_locales(ctx, d, e, _nz)
    _solo_el_nombre_de_un_local(ctx, d, e, _nz)
    _conteo_de_locales(ctx, d, e, _nz)
    _pasillo_completo(ctx, d, e, _nz)
    if not e.es_local_concreto and not getattr(e, "_zona_por_codigo", False) and \
            (e.accion == "locales" or (e.accion == "no_hay" and getattr(ctx, "_any3_seguras", []))):
        await revisar_lista(ctx, d, e)
    return e


_CINE_MALL = re.compile(r"\b(5|cinco) estrellas\b|\bbajo las estrellas\b|\bteatrino\b|\bcine (al aire libre|navide[nñ]\w*|"
                        r"gratis|familiar)\b|\bpeliculas? (gratis|al aire libre|navide[nñ]\w*)\b")


_ZAPATOS = re.compile(r"\b(unos|unas|un par|par de|zapat\w*|calzado|nike|adidas|puma|reebok|skechers|asics|"
                      r"deportiv\w*|correr|running|talla|tallas|suela|guayos)\b")


def _tennis_es_la_tienda(ctx, d, e, _nz) -> None:
    """09/12: «y tennis», «para comprar en tennis», «quiero algo de tennis» → salió la lista de locales que venden
    tenis (zapatos). Para el centro comercial, «tennis» con doble n es la tienda Tennis (ropa). Si el mensaje no habla
    de zapatos (unos tennis, Nike, talla…), va la ficha de la tienda."""
    t = _nz(ctx.mensaje)
    if not re.search(r"(?<![\w'’])tennis\b", t) or re.search(r"\bd\W?italy\b|\bditaly\b", t) or _ZAPATOS.search(t):
        return
    if e.accion in ("emergencia_queja", "administracion", "domicilios"):
        return
    tienda = next((i for i, l in (d.locales or {}).items() if _nz(l.nombre) == "tennis"), None)
    if not tienda or (e.accion == "locales" and e.ids == [tienda]):
        return
    ctx.traza.alerta(f"«{ctx.mensaje[:60]}»: «tennis» con doble n es la tienda Tennis → {e.accion} {e.ids[:6]} → {tienda}")
    e.accion, e.ids, e.es_local_concreto, e.tambien, e.tambien_producto = "locales", [tienda], True, [], ""


def _no_hay_pero_nombra_locales(ctx, d, e, _nz) -> None:
    """05/12: «¿a cuántos pasillos del Punto de Información queda Alucinada?» → «En El Puente no encontré un local que
    lo ofrezca». Si el cerebro dice que no hay pero el mensaje nombra locales que SÍ existen, se dan esos locales con
    su ubicación (es lo que sí sabemos)."""
    if e.accion != "no_hay":
        return
    t = f" {_nz(ctx.mensaje)} "
    nombrados = []
    for i, l in (d.locales or {}).items():
        n = _nz(l.nombre)
        if len(n) >= 5 and re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", t) and i not in nombrados:
            nombrados.append(i)
    if not nombrados or len(nombrados) > 4:
        return
    ctx.traza.alerta(f"el cerebro dijo «no hay» pero el mensaje nombra locales que existen: {nombrados}")
    e.accion, e.ids, e.es_local_concreto = "locales", nombrados, len(nombrados) == 1
    e.pide = "ubicacion"


_PALABRAS_DE_RELLENO = {"hola", "buenas", "info", "informacion", "de", "del", "el", "la", "los", "las", "local", "tienda",
                        "sobre", "hablame", "dame", "quiero", "ver", "y", "me", "en", "por", "favor", "el local"}


def _solo_el_nombre_de_un_local(ctx, d, e, _nz) -> None:
    """21/12: «hamburgo» → salió la lista de locales que venden hamburguesas; era el local HAMBURGO 1718.
    Si el mensaje es solo el comienzo del nombre de UN local, y esas palabras no son algo que vendan otros locales
    («pizza», «sushi»: ahí sí busca el producto), es ese local."""
    if e.es_local_concreto or e.accion not in ("locales", "no_hay"):
        return
    palabras = [w for w in re.sub(r"[^\w\s]", " ", _nz(ctx.mensaje)).split() if w not in _PALABRAS_DE_RELLENO]
    if not 1 <= len(palabras) <= 3:
        return
    frase = " ".join(palabras)
    if len(frase) < 4:
        return
    candidatos = [i for i, l in (d.locales or {}).items() if re.match(rf"{re.escape(frase)}\b", _nz(l.nombre))]
    if len(candidatos) != 1:
        return
    elegido = candidatos[0]
    for i, l in (d.locales or {}).items():
        if i != elegido and any(frase in _nz(p) for p in (l.productos or [])):
            return                    # otros locales lo venden: es una búsqueda de producto
    if e.accion == "locales" and e.ids == [elegido]:
        return
    ctx.traza.alerta(f"«{ctx.mensaje[:40]}» es el nombre del local {d.locales[elegido].nombre}: {e.accion} {e.ids[:6]} → {elegido}")
    e.accion, e.ids, e.es_local_concreto, e.tambien, e.tambien_producto = "locales", [elegido], True, [], ""


_CUANTOS = re.compile(r"\bcuant[oa]s\b.*\b(locales?|tiendas?|negocios?|marcas?|establecimientos?|almacenes?|"
                      r"restaurantes?|bares?|cafeterias?|heladerias?|zapaterias?|opticas?|droguerias?|"
                      r"consultorios?|oficinas?)\b")
_TODOS = re.compile(r"\b(todos los|todas las|lista (completa )?de)\s+(locales|tiendas|negocios|marcas|almacenes)\b")
_VENDEN = re.compile(r"\b(venden?|vendan|ofrecen?|ofrezcan|tienen|manejan?|comercializan?)\b")


def _conteo_de_locales(ctx, d, e, _nz) -> None:
    """30/12: «¿cuántos locales hay?» → «no encontré un local que lo ofrezca». El conteo lo hace el código y está en
    el directorio (K «Cantidad de locales…»); si el cerebro igual dice «no hay», pide aclarar o intenta listar más
    de 40 locales («dame todas las marcas»: 15 000 caracteres), se responde con el conteo."""
    t = _nz(ctx.mensaje)
    if not (_CUANTOS.search(t) or _TODOS.search(t)) or _VENDEN.search(t):
        return
    k = next((i for i, v in (d.info or {}).items() if v.get("fuente") == "conteo"), None)
    if not k:
        return
    lista_enorme = e.accion == "locales" and len(e.ids) > 40
    if e.accion not in ("no_hay", "aclarar") and not lista_enorme:
        return
    ctx.traza.alerta(f"«{ctx.mensaje[:50]}»: es el conteo de locales → {e.accion} ({len(e.ids)} ids) → info {k}")
    e.accion, e.info_ids, e.ids, e.es_local_concreto, e.tambien = "info", [k], [], False, []


_LISTA_DE_ZONA = re.compile(r"\b(que|cuales|cuantos|todos los|lista)\b.*\b(locales?|tiendas?|negocios?|hay|queda\w*|esta\w*)\b|"
                            r"\blocales (de|del|en)\b")


def _pasillo_completo(ctx, d, e, _nz) -> None:
    """10/12: «¿qué locales quedan en el pasillo Pinchote?» → salieron 4 (Dotos, Manhattan, Mantra, Moma) y faltaron
    ROOTT+CO, VILLA SHOES, OXFORD y Polito. Si piden los locales de una zona, la lista la arma el código con TODOS
    los locales cuya zona es esa."""
    t = _nz(ctx.mensaje)
    t = re.sub(r"\bzona (de )?terrazas?\b|\bterrazas\b", "segundo piso", t)     # 18/12: «Zona Terrazas» es el Segundo Piso
    # 18/12: «Segundo Piso» es el nombre de una zona: «¿qué hay en el segundo piso?» puede llegar como "aclarar"
    nombra_zona_piso = bool(re.search(r"\bsegundo piso\b", t)) and not re.search(r"\btorre|consultorio|oficina", t)
    if e.accion not in ("locales", "no_hay") and not (e.accion == "aclarar" and nombra_zona_piso):
        return
    if e.es_local_concreto or not (_LISTA_DE_ZONA.search(t) or nombra_zona_piso):
        return
    zonas = {}
    for i, l in (d.locales or {}).items():
        if not l.es_torre and (l.zona or "").strip():
            zonas.setdefault(_nz(l.zona), []).append(i)
    pedida = None
    for z in sorted(zonas, key=len, reverse=True):
        nucleo = re.sub(r"^(pasillo|plazoleta de comidas|plazoleta|paseo|zona de|zona|plaza)\s+", "", z)
        tipo = z.split()[0]
        # «¿qué hay en Jumbo?» es la tienda, no el Pasillo Jumbo: se pide el nombre completo o «pasillo …»
        if len(nucleo) >= 4 and (re.search(rf"\b{re.escape(z)}\b", t) or
                                 (nucleo != z and re.search(rf"\b{tipo}\b", t) and re.search(rf"\b{re.escape(nucleo)}\b", t))):
            pedida = z
            break
    if not pedida:
        return
    todos = zonas[pedida]
    if set(todos) == set(e.ids):
        return
    ctx.traza.alerta(f"locales de «{pedida}»: el cerebro dio {len(e.ids)}, la zona tiene {len(todos)} → van todos")
    e.accion, e.ids, e.tambien, e.certeza = "locales", todos, [], "alta"
    e.es_local_concreto = False
    e._zona_por_codigo = True


def es_cine_del_mall(t: str) -> bool:
    return bool(_CINE_MALL.search(t)) and not re.search(r"\bcinelandia\b|\bcartelera\b|\bboletas?\b|\bmultiplex\b", t)


def _cine_del_mall(ctx, d, e, _nz) -> None:
    """02/12: «Cine 5 estrellas» (o «cine bajo las estrellas») es una actividad GRATIS del centro comercial en el
    Teatrino, dentro de la programación del mes; NO es la cartelera de Cinelandia. Si el cerebro lo manda a «cine» (o
    no lo encuentra), se corrige al evento que lo trae."""
    t = _nz(ctx.mensaje)
    if not es_cine_del_mall(t) or e.accion in ("eventos", "emergencia_queja", "administracion"):
        return
    for ide, ev in (d.eventos or {}).items():
        if re.search(r"estrellas|teatrino", _nz(f"{ev.name} {ev.description or ''}")):
            ctx.traza.alerta(f"«{ctx.mensaje[:60]}» es el cine del centro comercial (Teatrino), no Cinelandia: "
                             f"{e.accion} → eventos {ide}")
            e.accion, e.ids_eventos = "eventos", [ide]
            return


_NO_CABEZA = {"quiero", "busco", "necesito", "donde", "venden", "hay", "tienda", "tiendas", "local", "locales",
              "almacen", "comprar", "consigo", "conseguir", "algo", "unos", "unas", "algun", "alguna", "buen", "buena",
              "mejor", "barato", "barata", "economico", "economica", "para", "horario", "telefono", "numero", "carta",
              "lugar", "lugares", "sitio"}


def _raiz(p: str) -> str:
    for suf in ("es", "s"):
        if len(p) > 4 and p.endswith(suf):
            return p[: -len(suf)]
    return p


def declara(local, busqueda: str, solo_productos: bool = False) -> bool:
    """¿El local escribe en sus datos (productos, rubro o descripción; no basta el nombre) lo principal de lo que se
    busca, o un sinónimo de la lista de sinónimos? Lo principal es el primer concepto con contenido («chaqueta»
    en «chaqueta de cuero», «sudadera» en «sudaderas para niños»; «tenis» incluye «calzado deportivo»).
    Es la mitad de código de «responder de lo que se sabe»."""
    from any.conocimiento.buscador import _grupo_modificador, conceptos
    from any.conocimiento.texto import contiene_frase
    campos = (local.raices_productos | local.raices_productos_top) if solo_productos else \
        (local.raices_productos | local.raices_productos_top | local.raices_rubro | local.raices_descripcion)
    texto = " | ".join(([] if solo_productos else [local.rubro or ""]) + list(local.productos or []))
    # «bolsos y zapatos», «tenis o sandalias»: basta con que declare una de las partes
    for parte in re.split(r"\s+(?:y|o|e|u)\s+|,|/", busqueda or ""):
        cabeza = next((c for c in conceptos(parte) if c.palabra not in _NO_CABEZA and len(c.palabra) > 2
                       and not _grupo_modificador(c)), None)
        if cabeza is None:
            continue
        if cabeza.raices & campos or any(contiene_frase(f, texto) for f in (cabeza.frases or [])):
            return True
    return False


_REVISOR = """Eres el REVISOR de listas de Any, la asistente del Centro Comercial El Puente (San Gil).
Un cliente busca algo. Ya se armó una lista de locales y el buscador encontró otros posibles. Revisa CADA local
con sus datos ("vende", "desc", "para") y decide:
- QUITAR de la lista los que NO venden u ofrecen lo que el cliente busca. Ejemplos de lo que se quita: un
  restaurante en una búsqueda de ropa porque se llama "Casual"; una tienda de bolsos en una búsqueda de zapatos
  si no vende zapatos; una zapatería de cuero en una búsqueda de "tenis" si no dice que vende tenis; un local que
  solo coincide por una palabra de la descripción o del nombre.
- AGREGAR de los posibles los que SÍ lo venden u ofrecen.
Respeta los filtros del cliente: "para mujer/dama", "para hombre", "para niños/bebé", "para el colegio": solo
quedan los que cumplen o venden para todos. Precio y calidad no filtran (no hay esos datos).
Respeta el PROPÓSITO: si quiere COMPRAR algo, no entra un local donde eso solo se USA (una atracción con motos
eléctricas para niños no vende motos); si quiere un USO concreto, no entra lo que no sirve para eso (una mochila
artesanal tradicional no es un morral escolar; ropa deportiva no es un vestido de baño, salvo que lo declare).
El rubro NO manda: si un local DECLARA en "vende" lo buscado, SÍ sirve aunque su rubro sea otro (una atracción
infantil que también vende dulces, gomitas y snacks SÍ entra en «dulces» o «gomitas»).
Si un local vende varias cosas y entre ellas está lo buscado, SÍ sirve. Ante la duda con uno de la lista, se
queda; ante la duda con uno posible, no entra.
Además di en "lo_declaran" TODOS los locales (de la lista y de los posibles) que DECLARAN en sus datos lo
buscado o algo que claramente lo incluye ("chaquetas" incluye chaqueta de cuero; "ropa infantil" NO declara
sudaderas). Si un posible lo declara, también va en "agregar". Un concesionario de carros no declara vender llantas; una tienda de juegos con carritos
eléctricos no vende motos eléctricas.
Responde SOLO JSON: {"quitar": ["L…"], "agregar": ["L…"], "lo_declaran": ["L…"], "razon": "frase corta"}"""


async def revisar_lista(ctx, d: Directorio, e: Eleccion):
    """Segunda IA, con poco texto y los datos COMPLETOS de cada local, revisa la lista del cerebro:
      - quita los que no son (el cerebro leyendo 137 locales a veces mete uno de más: «Calzado Rich» en «tenis»);
      - agrega los que el buscador encontró con seguridad y el cerebro pasó por alto (STOP JEANS, Pololos, TOTTO);
      - si el cerebro dijo «no hay» pero el buscador sí encontró algo, decide si de verdad sirve («seguros» → SOAT).
    Límites en código: nunca quita más de la mitad, y solo agrega locales que encontró el buscador."""
    import asyncio
    from .directorio import linea_local
    elegidos = list(e.ids)
    posibles = [i for i in getattr(ctx, "_any3_seguras", []) if i not in elegidos]
    if len(elegidos) <= 2 and e.accion == "locales":
        # 15/12: «¿qué restaurantes venden perros calientes?» → el cerebro eligió solo HAMBURGO 1718 y Mero Merito
        # (que dice «Hot Dog») no se revisó. Los que tienen ESCRITO lo buscado en sus productos entran a revisión.
        busq = e.busqueda or e.consulta or ctx.mensaje
        extra = [i for i, l in d.locales.items() if i not in elegidos and i not in posibles and not l.es_torre
                 and declara(l, busq, solo_productos=True)]
        posibles = extra[:10] + posibles
    posibles = posibles[:15]
    if len(elegidos) < 2 and not posibles:
        return
    texto = (f"EL CLIENTE BUSCA: {e.consulta or ctx.mensaje}\n(mensaje original: {ctx.mensaje})\n\n"
             f"LISTA ARMADA:\n" + ("\n".join(linea_local(i, d.locales[i]) for i in elegidos) or "(vacía)")
             + "\n\nPOSIBLES QUE ENCONTRÓ EL BUSCADOR:\n"
             + ("\n".join(linea_local(i, d.locales[i]) for i in posibles) or "(ninguno)"))
    try:
        r = await asyncio.wait_for(llm.completar(
            [{"role": "system", "content": _REVISOR}, {"role": "user", "content": texto}],
            json_salida=True, temperatura=0, max_tokens=3000, razonamiento="low", timeout_s=10), timeout=11)
        ctx.traza.llm("revisor_lista", r)
        j = r.json()
    except Exception as ex:
        ctx.traza.alerta(f"el revisor de la lista falló (se deja la elección del cerebro): {ex}")
        return
    quitar = [i for i in (str(x).strip().upper() for x in (j.get("quitar") or [])) if i in elegidos]
    # Búsqueda por un NOMBRE que llevan todos los elegidos («Cajasan»): son todos, no se quita ninguno (26/11)
    from any.conocimiento.texto import normalizar as _n
    marca = _n(e.busqueda or "")
    if quitar and len(marca) >= 4 and all(marca in _n(d.nombre(i)) for i in elegidos):
        ctx.traza.alerta(f"búsqueda por el nombre «{e.busqueda}»: no se quita ninguno de sus locales")
        quitar = []
    # Nunca se quita un local que tiene ESCRITO en sus datos lo buscado (18/11: Road Trip es «Entretenimiento»
    # pero vende dulces y gomitas, y no salía en «gomitas» ni en «dulces»).
    salvados = [i for i in quitar if declara(d.locales[i], e.busqueda or e.consulta or ctx.mensaje, solo_productos=True)]
    if salvados:
        ctx.traza.alerta(f"el revisor quería quitar {[d.nombre(i) for i in salvados]}, pero lo declaran: se quedan")
        quitar = [i for i in quitar if i not in salvados]
    agregar = [i for i in (str(x).strip().upper() for x in (j.get("agregar") or [])) if i in posibles]
    if quitar and len(quitar) > len(elegidos) / 2:
        ctx.traza.alerta(f"el revisor quería quitar {len(quitar)} de {len(elegidos)}: se ignora (demasiado)")
        quitar = []
    quedan = [i for i in elegidos if i not in quitar]
    # Quién DECLARA en sus datos lo buscado: lo que diga la IA + lo que el código encuentra escrito tal cual
    # (12/11: «chaqueta de cuero» → ESPRIT dice «chaquetas» y la IA no lo agregó).
    # El código solo clasifica a los ya elegidos (nunca agrega por una palabra suelta: «comida» está en todos los
    # restaurantes); un posible entra solo si la IA dice que lo declara.
    elegidos_ = quedan + [i for i in agregar if i not in quedan]
    por_ia = {str(x).strip().upper() for x in (j.get("lo_declaran") or [])}
    por_codigo = {i for i in elegidos_ if declara(d.locales[i], e.busqueda or e.consulta or ctx.mensaje)}
    declaran = [i for i in elegidos_ if i in (por_ia | por_codigo)] + \
        [i for i in posibles if i in por_ia and i not in elegidos_]
    if declaran:
        # Se responde con lo que SE SABE: primero los que lo declaran; los demás van aparte, como sugerencia
        e.ids = declaran
        e.tambien = [i for i in elegidos_ if i not in declaran][:8]
        if e.accion == "no_hay":
            e.accion = "locales"
        e.certeza = "alta"
    else:
        e.ids = quedan + agregar
        if e.accion == "no_hay" and e.ids:
            e.accion = "locales"
        if e.ids and "lo_declaran" in j:
            # nadie dice venderlo: se responde como «podrías encontrarlo… confírmalo», nunca como un hecho
            e.certeza = "probable"
    ctx.traza.paso("revisor_lista", {"quitados": [d.nombre(i) for i in quitar], "agregados": [d.nombre(i) for i in agregar],
                                     "lo_declaran": [d.nombre(i) for i in declaran], "certeza": e.certeza,
                                     "tambien_podrian": [d.nombre(i) for i in e.tambien],
                                     "revisados_posibles": [d.nombre(i) for i in posibles], "razon": j.get("razon")})
