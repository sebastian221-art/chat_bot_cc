"""
Guardias: lo que se revisa SIEMPRE, antes y después del flujo, en código.

Entrada
  - pausa_humana: si un asesor tomó la conversación desde el panel, Any no responde.
  - privacidad:   "eliminar mis datos" con confirmación (Ley 1581) y aviso la primera vez.
Salida
  - formato:   WhatsApp (*negrita simple*, sin #, ---, tablas), sin IDs internos.
  - pisos:     fuera de la Torre Médica no se habla de pisos/niveles; nunca "Piso 1".
  - teléfonos: un número que no está en los datos se marca y se quita (no se inventa).
  - equidad:   si el flujo entregó una lista que debe ir completa, se completa.
  - emergencia: siempre Punto de Información + seguridad + línea del mall.
  - nunca vacía.
Cada corrección queda como alerta en la traza.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from ..conocimiento.texto import alguna_frase, normalizar, solo_digitos
from . import estado as est
from . import mensajes
from .tipos import Contexto, Respuesta

# ── Entrada ───────────────────────────────────────────────────────


def bot_en_pausa(db: Session, telefono: str, ahora: datetime) -> bool:
    from models.conversation_flag import ConversationFlag
    f = db.get(ConversationFlag, telefono)
    if not f or not f.bot_paused_until:
        return False
    hasta = f.bot_paused_until
    hasta = hasta.replace(tzinfo=timezone.utc) if hasta.tzinfo is None else hasta
    return hasta > ahora.astimezone(timezone.utc)


_VERBO_BORRAR = re.compile(r"\b(borr|elimin|elimn|suprim|quit)\w*")
_COSA_DATOS = re.compile(r"\b(datos?|informacion|historial|conversacion(es)?|chat|mensajes)\b")
_SI = re.compile(r"^(si|sii+|claro|dale|ok|okay|listo|confirmo|de una|hagale|hazlo|por favor|obvio|correcto)\b")


def pide_borrado(texto: str) -> bool:
    """«borrar mis datos», «eliminar datos», «quiero que borren mi información»…"""
    n = normalizar(texto or "")
    return bool(alguna_frase(mensajes.frases("frases_borrado"), texto)) or \
        bool(_VERBO_BORRAR.search(n) and _COSA_DATOS.search(n))


def confirma_borrado(texto: str) -> bool:
    """«sí, eliminar», «si borralos», «sí», «dale», «bórralos», «elimínalos»… pero no «no»."""
    n = normalizar(texto or "").strip(" .!¡?¿,")
    if re.search(r"\bno\b", n) or re.search(r"\b(mejor no|cancel|espera)\w*", n):
        return False
    return bool(alguna_frase(mensajes.frases("frases_confirmar_borrado"), texto) or _SI.search(n) or
                (len(n.split()) <= 4 and _VERBO_BORRAR.search(n)))


def _acaba_de_negarse(ctx: Contexto) -> bool:
    """El último mensaje de Any fue la pregunta o la cancelación del borrado (el cliente insiste)."""
    ultimo = next((t.texto for t in reversed(ctx.historial) if t.rol == "assistant"), "")
    return "no borré nada" in ultimo or "¿Confirmas?" in ultimo


def privacidad(ctx: Contexto) -> Respuesta | None:
    """Pedido de borrado y su confirmación. Devuelve la respuesta si el mensaje era de privacidad."""
    e = ctx.estado
    if e.datos.get("borrado_pendiente") and e.flujo_activo == "privacidad":
        if confirma_borrado(ctx.mensaje):
            tablas = borrar_datos(ctx.db, ctx.telefono)
            ctx.traza.paso("privacidad_borrado", {"tablas": tablas})
            e.terminar_flujo()
            e.ultimas_entidades = {}
            return Respuesta(mensajes.texto("borrado_hecho"), "privacidad", meta={"borrado": tablas, "sin_promo": True})
        e.terminar_flujo()
        ctx.traza.paso("privacidad_cancelado")
        return None if len(ctx.mensaje.split()) > 3 else \
            Respuesta(mensajes.texto("borrado_cancelado"), "privacidad", meta={"sin_promo": True})
    insiste = _acaba_de_negarse(ctx) and _VERBO_BORRAR.search(normalizar(ctx.mensaje or ""))
    if pide_borrado(ctx.mensaje) or insiste:
        e.activar("privacidad", {"borrado_pendiente": True})
        return Respuesta(mensajes.texto("borrado_confirmar"), "privacidad", meta={"sin_promo": True})
    return None


# Tablas con datos del cliente: se borra toda fila de su teléfono.
COLUMNAS_TELEFONO = ("phone_number", "telefono", "customer_phone", "phone")
TABLAS_EXCLUIDAS = {"stores", "mall_info", "info_points", "users", "store_users"}


def borrar_datos(db: Session, telefono: str) -> dict:
    """Derecho de supresión completo: busca en TODAS las tablas una columna de teléfono del cliente."""
    insp = inspect(db.get_bind())
    hecho = {}
    for tabla in insp.get_table_names():
        if tabla in TABLAS_EXCLUIDAS:
            continue
        cols = {c["name"] for c in insp.get_columns(tabla)}
        col = next((c for c in COLUMNAS_TELEFONO if c in cols), None)
        if not col:
            continue
        try:
            r = db.execute(text(f'DELETE FROM "{tabla}" WHERE "{col}" = :t'), {"t": telefono})
            if r.rowcount:
                hecho[tabla] = r.rowcount
        except Exception:
            db.rollback()
    db.commit()
    return hecho


def aviso_privacidad(ctx: Contexto, respuesta: Respuesta):
    """La primera vez, el aviso va como mensaje previo; la respuesta a la pregunta igual sale."""
    if ctx.modo == "eval" or est.aviso_ya_mostrado(ctx.db, ctx.telefono):
        return
    av = mensajes.valor("aviso_privacidad") or {}
    respuesta.previos.insert(0, mensajes.texto("aviso_privacidad"))
    est.marcar_aviso(ctx.db, ctx.telefono, str(av.get("version", "")), ctx.ahora)
    ctx.traza.paso("aviso_privacidad", "mostrado")


# ── Salida ────────────────────────────────────────────────────────

LINEA_MALL = "3174320138"
# Pasos de la traza cuyos datos cuentan como "verificados" (lo que escribió el cliente en su pedido también)
PASOS_CON_DATOS = ("datos_reunidos", "herramienta", "promocion_elegida", "domicilio_datos", "vision")
_PISO = re.compile(r"\s*\(?\b(?:en el |en |del )?(?:piso|nivel|planta)\s+(?:\d+|uno|dos|tres|cuatro|cinco|seis)\b\)?",
                   re.IGNORECASE)
_PISO_ORDINAL = re.compile(r"\s*\(?\b(?:en el |en |del |el )?(?:\d+\s?(?:\.?\s?[º°o]|er|do|ro|to)|primer|primero|segundo|"
                          r"tercer|tercero|cuarto|quinto|sexto)\s+(?:piso|nivel|planta)\b\)?", re.IGNORECASE)
_ID_INTERNO = re.compile(r"\[(?:TIENDA|ID|LOCAL)[^\]]*\]|\bID:\s*\d+\b", re.IGNORECASE)
_TELEFONO = re.compile(r"(?<!\d)(?:\+?57[\s-]?)?3\d{2}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")


_VOSEO = {"recibís": "recibes", "tenés": "tienes", "podés": "puedes", "querés": "quieres", "sabés": "sabes",
          "registrálas": "regístralas", "registralas": "regístralas", "mirá": "mira", "fijate": "fíjate",
          "escribí": "escribe", "acercate": "acércate", "participá": "participa", "aprovechá": "aprovecha"}


def formato_whatsapp(t: str) -> str:
    t = re.sub(r"[\u200b\u200c\u200e\u200f\u2060\ufeff\u00ad]", "", t)   # invisibles ("Barichar\u200ba"); el \u200d une emojis
    t = re.sub(r"(\b[Pp]asillo\s+\*?[A-Za-zÁÉÍÓÚáéíóúÑñ]+)\*([a-záéíóúñ]{1,3})\b", r"\1\2*", t)   # "*Pasillo Barichar*a"
    for vos, tu in _VOSEO.items():                                 # "recibís" → "recibes" (tuteo colombiano)
        t = re.sub(rf"(?i)\b{vos}\b", lambda m, tu=tu: tu.capitalize() if m.group(0)[0].isupper() else tu, t)
    t = re.sub(r"\*\*(.+?)\*\*", r"*\1*", t)                     # **x** → *x*
    t = re.sub(r"^(\s*)(?:[•\-]\s*)?\*\s+(?=\*\S)", r"\1• ", t, flags=re.MULTILINE)   # "• * *Locales:*" → "• *Locales:*"
    t = re.sub(r"^(\s*)•(?:\s*•)+", r"\1•", t, flags=re.MULTILINE)                       # "• • *Locales:*" → "• *Locales:*"
    t = re.sub(r"__(.+?)__", r"*\1*", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.MULTILINE)   # títulos
    t = re.sub(r"^\s*[-*_]{3,}\s*$", "", t, flags=re.MULTILINE)   # ---
    lineas = []
    for l in t.split("\n"):
        if re.match(r"^\s*\|?\s*:?-{2,}", l):                     # separador de tabla
            continue
        if l.count("|") >= 2:                                      # fila de tabla → viñeta
            celdas = [c.strip() for c in l.strip().strip("|").split("|") if c.strip()]
            l = "• " + " — ".join(celdas)
        lineas.append(l)
    t = "\n".join(lineas)
    t = re.sub(r"^\s*[-*]\s+", "• ", t, flags=re.MULTILINE)       # viñetas uniformes
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


_DINERO = re.compile(r"\$\s?\d{1,3}(?:[ \u00a0\u202f.,]\d{3})+(?!\d)(?:\s?(?:millones|millón|millon|mil)\b)?|"
                     r"\$\s?\d[\d.,]*(?:\s?(?:millones|millón|millon|mil)\b)?|\b\d{1,3}(?:[.,]\d{3})+\b|"
                     r"\b\d+(?:[.,]\d+)?\s?%|"
                     r"\b\d{1,3}(?:[ \u00a0\u202f]\d{3})+\s?(?:[cC][oO][pP]|[pP]esos)\b")


def _cifra(x: str) -> str:
    """'$ 18.000' → '18000' · '20 %' → '20%' · '$47,500' → '47500' · '$13 millones' → '13000000' · '$2 mil' → '2000'."""
    pct = "%" if "%" in x else ""
    base = x.split("%")[0]
    m = re.search(r"(millones|millón|millon|mil)\b", base, re.I)
    if m:
        num = re.search(r"\d+(?:[.,]\d+)?", base)
        if num:
            n = num.group(0)
            if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", n):     # "$1.500 millones": el punto es de miles
                v = float(re.sub(r"[.,]", "", n))
            else:
                v = float(n.replace(",", "."))
            return str(int(round(v * (1_000 if m.group(1).lower() == "mil" else 1_000_000))))
    d = re.sub(r"[^\d]", "", base)
    return d + pct


def _cifras_validas(ctx: Contexto) -> set[str]:
    # lo que dijo el propio cliente también vale: «¿venden productos 100 % cuero?» → la respuesta repite «100 %»
    # (25/11: se borraba justo la línea que contestaba, y quedaba solo la ficha)
    validas = {_cifra(m) for m in _DINERO.findall(getattr(ctx, "mensaje", "") or "")}
    for p in ctx.traza.pasos:
        if p["paso"] in PASOS_CON_DATOS:
            for m in _DINERO.findall(str(p["detalle"])):
                validas.add(_cifra(m))
    return validas


_MESES = {m: i + 1 for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                          "septiembre", "octubre", "noviembre", "diciembre"])}
_FECHA_NUM = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})\b")
_FECHA_TXT = re.compile(r"\b(\d{1,2})\s+de\s+(" + "|".join(_MESES) + r")(?:\s+de(?:l)?\s+(\d{4}))?\b", re.I)


def _fechas(texto: str) -> set[tuple]:
    """Fechas completas (día, mes, año) y parciales (día, mes) escritas en el texto."""
    out = set()
    for d, m, a in _FECHA_NUM.findall(texto):
        out.add((int(d), int(m), int(a)))
    for d, m, a in _FECHA_TXT.findall(normalizar(texto)):
        out.add((int(d), _MESES[m.lower()], int(a)) if a else (int(d), _MESES[m.lower()]))
    return out


def _fechas_validas(ctx: Contexto) -> set[tuple]:
    validas = set()
    a = ctx.ahora if hasattr(ctx, "ahora") else None
    if a:
        for k in range(0, 8):   # hoy y la semana que viene ("este domingo 26 de octubre")
            from datetime import timedelta
            f = (a + timedelta(days=k)).date()
            validas |= {(f.day, f.month, f.year), (f.day, f.month)}
    for p in ctx.traza.pasos:
        if p["paso"] in PASOS_CON_DATOS:
            for t in _fechas(str(p["detalle"])):
                validas.add(t)
                validas.add(t[:2])
    return validas


def _telefonos_validos(respuesta: Respuesta, ctx: Contexto) -> set[str]:
    validos = {LINEA_MALL, "123"}
    validos |= {solo_digitos(x)[-10:] for x in respuesta.meta.get("telefonos_validos", [])}
    # todo número que haya llegado en los datos del flujo o de herramientas es válido
    for p in ctx.traza.pasos:
        if p["paso"] in PASOS_CON_DATOS:
            for m in _TELEFONO.findall(str(p["detalle"])):
                validos.add(solo_digitos(m)[-10:])
            for m in re.findall(r"wa\.me/57(\d{10})", str(p["detalle"])):
                validos.add(m)
    return validos


PASILLOS = ["Barichara", "Vélez", "Socorro", "Charalá", "Páramo", "Curití", "Pinchote"]
# 21/12: «ese pasillo Jumbo no existe, este pasillo se llama Paseo San Gil» (centro comercial)


def _corregir_pasillos(ctx: Contexto, t: str) -> str:
    """'Pasillo Barichra' → 'Pasillo Barichara'. Un pasillo que no existe se marca para revisión."""
    import difflib
    oficiales = {normalizar(p): p for p in PASILLOS}

    def cambiar(m):
        nombre = m.group(1)
        n = normalizar(nombre)
        if n == "la":           # «Pasillo La Ceiba» (base del 14/11)
            return m.group(0)
        if n == "jumbo":        # 21/12: no existe; es el Paseo San Gil
            ctx.traza.alerta("«Pasillo Jumbo» no existe → Paseo San Gil")
            return "Paseo San Gil"
        if n in oficiales:
            return f"{m.group(0)[:-len(nombre)]}{oficiales[n]}" if nombre != oficiales[n] else m.group(0)
        cerca = difflib.get_close_matches(n, list(oficiales), n=1, cutoff=0.75)
        if cerca:
            ctx.traza.alerta(f"pasillo mal escrito «{nombre}» → {oficiales[cerca[0]]}")
            return f"{m.group(0)[:-len(nombre)]}{oficiales[cerca[0]]}"
        ctx.traza.alerta(f"pasillo que no existe: «{nombre}» (revisar)")
        return m.group(0)
    return re.sub(r"\b[Pp]asillo\s+\*?([A-Za-zÁÉÍÓÚáéíóúÑñ]+)", cambiar, t)


NOMBRES_FIJOS = {"Punto de Información", "Torre Médica", "Plazoleta de Comidas La Ceiba", "Plaza Principal",
                 "Segundo Piso", "Plazoleta Dunas", "Paseo de la Cruz", "Paseo San Gil", "Paseo Chicamocha", "Dunas Club Bar",
                 "Cinelandia Múltiplex", "Pasillo Pinchote", "Plazoleta Guanentá", "Lobby Torre Empresarial",
                 "Zona de Parqueaderos", "Pasillo La Ceiba", "Miradores del Fonce",
                 "Cajasan Local 301"}
CLAVES_NOMBRES = {"nombre", "lugar", "zona", "titulo", "local", "location", "donde_registrar"}


def _nombres_de_los_datos(ctx: Contexto) -> set[str]:
    """Nombres propios que llegaron en los datos del turno (eventos, lugares, locales, películas)."""
    out: set[str] = set()

    def recorrer(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in CLAVES_NOMBRES and isinstance(v, str) and 6 <= len(v) <= 60:
                    out.add(v.strip())
                recorrer(v)
        elif isinstance(x, list):
            for v in x:
                recorrer(v)
    for p in ctx.traza.pasos:
        if p["paso"] == "datos_reunidos" and isinstance(p["detalle"], dict):
            recorrer(p["detalle"].get("hechos"))
    return out


def _texto_de_los_datos(ctx: Contexto) -> str:
    """Todo lo que llegó en los datos del turno, normalizado (para saber si algo que escribió la IA está ahí)."""
    import json
    partes = []
    for p in getattr(getattr(ctx, "traza", None), "pasos", []) or []:
        if p.get("paso") == "datos_reunidos" and isinstance(p.get("detalle"), dict):
            partes.append(json.dumps(p["detalle"].get("hechos"), ensure_ascii=False, default=str))
    return normalizar(" ".join(partes))


def _corregir_nombres(ctx: Contexto, t: str) -> str:
    """'Plazaleta Guamerá' → 'Plazoleta Guanentá': un nombre de los datos mal copiado se devuelve a como es."""
    import difflib
    if re.search(r"(?i)\bel puente de informaci[oó]n\b", t):     # confusión conocida del modelo
        ctx.traza.alerta("nombre mal copiado «El Puente de Información» → Punto de Información")
        t = re.sub(r"(?i)\bel puente de informaci[oó]n\b", "Punto de Información", t)
    nombres = _nombres_de_los_datos(ctx) | NOMBRES_FIJOS | {f"Pasillo {p}" for p in PASILLOS}
    # 30/12: en una lista larga «Optica americana» no venía en los datos del turno y «americana» se «corrigió» a
    # AMERICANINO. Todo nombre real del catálogo queda protegido, aunque no haya llegado en los datos.
    catalogo: set[str] = set()
    try:
        from ..conocimiento.catalogo import locales as _todos
        catalogo = {l.nombre.strip() for l in _todos(ctx.db, incluir_torre=True, incluir_servicios=True)
                    if l.nombre and len(l.nombre.strip()) >= 6}
    except Exception:
        pass
    exactos = {normalizar(n) for n in nombres | catalogo}
    protegidos: list[str] = []

    def _proteger(m):
        protegidos.append(m.group(0))
        return f"⟦N{len(protegidos) - 1}⟧"
    # 05/12: «De paso: Jumbo…» se volvía «De Pasillo JUMBO…» (parecía un nombre mal copiado)
    t = re.sub(r"(?i)\bde paso\b:?", _proteger, t)
    for nombre in sorted(nombres | catalogo, key=len, reverse=True):
        if len(nombre) >= 6:
            t = re.sub(re.escape(nombre), _proteger, t, flags=re.IGNORECASE)
    for nombre in sorted(nombres, key=len, reverse=True):
        if nombre in t:
            continue
        n = len(nombre.split())
        palabras_t = re.findall(r"\S+", t)
        for i in range(len(palabras_t) - n + 1):
            trozo = " ".join(palabras_t[i:i + n]).strip("*.,;:()¡!¿?")
            if len(trozo) < 6 or trozo == nombre or "*" in trozo or "⟦" in trozo or normalizar(trozo) in exactos:
                continue   # otro nombre real de los datos no se toca
            a, b = normalizar(trozo), normalizar(nombre)
            if [w.rstrip("s") for w in a.split()] == [w.rstrip("s") for w in b.split()]:
                continue      # «tarjeta bono regalo» vs «Tarjetas bono regalo»: es lo mismo en singular
            # parecido en conjunto Y palabra por palabra ("no tengo información" no es "Punto de Información")
            if a != b and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8 and all(
                    difflib.SequenceMatcher(None, x, y).ratio() >= 0.6 for x, y in zip(a.split(), b.split())):
                ctx.traza.alerta(f"nombre mal copiado «{trozo}» → {nombre}")
                t = t.replace(trozo, nombre)
    return re.sub(r"⟦N(\d+)⟧", lambda m: protegidos[int(m.group(1))], t)


def _sin_entradas_colgando(t: str) -> str:
    """Quita una línea que termina en ':' si lo que la seguía (la lista) fue retirado por una guardia."""
    lineas = t.split("\n")
    out = []
    for i, l in enumerate(lineas):
        if l.rstrip().endswith(":"):
            siguiente = next((x for x in lineas[i + 1:] if x.strip()), "")
            if not siguiente.lstrip().startswith(("•", "-", "*", "1", "2", "3", "4", "5", "6", "7", "8", "9")):
                continue
        out.append(l)
    return "\n".join(out).strip()


_TITULO = re.compile(r"^\s*(\*[^*\n]{2,70}\*\s*:?|[^\n]{2,90}:)\s*$")


def _sin_titulos_vacios(t: str) -> str:
    """09/12 (cartelera): se quitaron los precios inventados y quedaron «*Boletas (tarifas de hoy)*» y «en la
    confitería tienes:» sin nada debajo. Un título (o una línea que termina en «:») sin contenido se quita."""
    for _ in range(2):
        lineas = t.split("\n")
        out = []
        for i, l in enumerate(lineas):
            if _TITULO.match(l) and not l.lstrip().startswith(("•", "-")):
                siguiente = next((x for x in lineas[i + 1:] if x.strip()), "")
                if not siguiente or _TITULO.match(siguiente) and not siguiente.lstrip().startswith(("•", "-")):
                    continue
            out.append(l)
        t = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return t


# Nombres de local que también son palabras comunes: solo se ponen en mayúscula cuando van en *negrita*
_NOMBRES_PALABRA = {"claro", "merecido", "rich", "tru", "densa", "pintemos", "tennis", "enjoy", "popsy"}


_LUGARES_MAL_ESCRITOS = [
    # el afiche se lee con visión y a veces sale mal; aunque el dato guardado esté mal, al cliente le llega bien
    (re.compile(r"(?i)\bplaz[a-z]*\s+gua(?:m|n)[a-záéíóú]*\b"), "Plazoleta Guanentá"),
]


def corregir_lugares(texto: str) -> str:
    for patron, bueno in _LUGARES_MAL_ESCRITOS:
        texto = patron.sub(bueno, texto)
    return texto


def _sin_dobles(t: str) -> str:
    return re.sub(r"(.)\1+", r"\1", normalizar(t))


def _nombre_exacto_del_local(ctx: Contexto, t: str) -> str:
    """25/11: la tienda TENNIS salía escrita «*Tenis*» (con una n, como los zapatos) y no se distinguía de cuál era
    cuál. Si la respuesta es la ficha de un local cuyo nombre también es una palabra común (Tennis/tenis), el nombre
    en negrilla escrito con letras de menos o de más se cambia por el nombre exacto del local."""
    local = str((getattr(getattr(ctx, "decision", None), "entidades", None) or {}).get("local") or "").strip()
    if not local or normalizar(local) not in _NOMBRES_PALABRA:
        return t
    clave = _sin_dobles(local)

    def _fijar(m):
        dentro = m.group(1)
        if _sin_dobles(dentro) == clave and normalizar(dentro) != normalizar(local):
            return f"*{local}*"
        return m.group(0)
    return re.sub(r"\*([^*\n]{2,40})\*", _fijar, t)


# 10/12 (asistente del centro comercial): «Centro Comercial El Puente» y «El Puente» son nombres propios y van con
# mayúscula inicial; también las marcas. «el puente peatonal» (el de Parque Cajasan) es un puente, no el nombre.
_MALL = [
    (re.compile(r"(?i)\bcentro\s+comercial\s+el\s+puente\b"), "Centro Comercial El Puente"),
    (re.compile(r"(?i)\bc\.?\s?c\.?\s+el\s+puente\b"), "CC El Puente"),
    (re.compile(r"\b(?:el|El|EL)\s+(?:puente|Puente|PUENTE)\b(?!\s+peatonal)"), "El Puente"),
]
MARCAS = ["Western Union", "Bancolombia", "Nike", "Adidas", "Reebok", "Skechers", "Asics", "Bubble Gummers", "Cencosud",
          "Nequi", "Daviplata", "Addi", "Sistecrédito", "Samsung", "Xiaomi", "Motorola", "Huawei", "Disney", "Visa",
          "Mastercard", "Cinelandia", "Cajasan", "Fenalco", "Coomuldesa", "Mac Pollo", "Speed Car", "Colorín",
          "La Caliente Digital", "El Libro Total"]


def nombres_propios(texto: str) -> str:
    """El nombre del centro comercial y las marcas con mayúscula inicial (si vienen todo en minúscula)."""
    if not texto:
        return texto
    links: list[str] = []

    def _apartar(m):
        links.append(m.group(0))
        return f"⟦P{len(links) - 1}⟧"
    t = re.sub(r"https?://\S+|\S+@\S+|@\w+", _apartar, texto)
    for patron, bueno in _MALL:
        t = patron.sub(bueno, t)
    for marca in MARCAS:
        t = re.sub(r"(?<![\wÁÉÍÓÚÑáéíóúñ])" + re.escape(normalizar(marca)).replace(r"\ ", r"\s+")
                   + r"(?![\wÁÉÍÓÚÑáéíóúñ])", marca, t)           # solo la forma toda en minúscula
    return re.sub(r"⟦P(\d+)⟧", lambda m: links[int(m.group(1))], t)


_SIGLAS = {"ESSA", "ISEM", "IPS", "EPS", "RTS", "FDS", "SAS", "CC", "J&A", "M&S", "BBQ", "VIP", "IICCT"}
_MENORES = {"de", "del", "al", "la", "las", "el", "los", "y", "e", "en", "a", "con", "por", "para"}


def nombre_propio(nombre: str) -> str:
    """«people plays» → «People Plays», «CASA DEL LIBRO» → «Casa del Libro», «D'ITALY tennis» → «D'Italy Tennis».
    Las palabras que ya vienen con mayúsculas y minúsculas mezcladas (FootPrints) y las siglas (FDS, IPS) se dejan."""
    def _cap(w):
        return re.sub(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+", lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(), w)
    out = []
    for i, w in enumerate(nombre.split(" ")):
        limpio = w.strip("().,")
        letras = [c for c in limpio if c.isalpha()]
        if not letras or limpio.upper() in _SIGLAS or ("&" in limpio and len(limpio) <= 4):
            out.append(w)
        elif i > 0 and w.lower() in _MENORES:
            out.append(w.lower())
        elif all(c.isupper() for c in letras) or all(c.islower() for c in letras):
            out.append(_cap(w))
        else:
            out.append(w)
    return " ".join(out)


def estilo_nombres() -> str:
    """«mayusculas» (pedido del 27/10: ZIRUS PIZZA) o «propio» (Zirus Pizza). Variable ANY_NOMBRES_LOCALES."""
    import os
    return "propio" if (os.environ.get("ANY_NOMBRES_LOCALES") or "").strip().lower() in ("propio", "primera",
                                                                                          "nombre_propio") else "mayusculas"


def nombres_en_mayuscula(ctx: Contexto, texto: str) -> str:
    """Pedido del centro comercial: los nombres de los locales van siempre en MAYÚSCULA (ZIRUS PIZZA).
    Con ANY_NOMBRES_LOCALES=propio van como nombre propio (Zirus Pizza). En los dos casos el nombre del centro
    comercial y las marcas van con mayúscula inicial (10/12)."""
    if not texto:
        return texto
    texto = nombres_propios(texto)
    try:
        from ..conocimiento.catalogo import locales
        nombres = sorted({l.nombre.strip() for l in locales(ctx.db) if not l.es_servicio and len(l.nombre.strip()) >= 3},
                         key=len, reverse=True)
    except Exception:
        return texto
    links: list[str] = []

    def _apartar(m):
        links.append(m.group(0))
        return f"⟦U{len(links) - 1}⟧"
    # 16/12: «Pasillo JUMBO»: el pasillo se llama así, no es el nombre del local en mayúscula
    t = re.sub(r"https?://\S+|\b[Pp]asillo\s+[Jj]umbo\b", lambda m: _apartar(m) if m.group(0).startswith("http")
               else (links.append("Pasillo Jumbo") or f"⟦U{len(links) - 1}⟧"), texto)
    t = _nombre_exacto_del_local(ctx, t)
    for n in nombres:
        patron = r"(?<![\wÁÉÍÓÚÑáéíóúñ])" + re.escape(n).replace(r"\ ", r"\s+") + r"(?![\wÁÉÍÓÚÑáéíóúñ])"
        if normalizar(n) in _NOMBRES_PALABRA:
            patron = r"(?<=\*)" + patron + r"(?=\*)"        # «¡Claro!» no es el local CLARO
        if estilo_nombres() == "propio":
            bonito = nombre_propio(n)
            t = re.sub(patron, lambda m, b=bonito: b, t, flags=re.IGNORECASE)
        else:
            t = re.sub(patron, lambda m: m.group(0).upper(), t, flags=re.IGNORECASE)
    return re.sub(r"⟦U(\d+)⟧", lambda m: links[int(m.group(1))], t)


_CAJERO_FALSO = re.compile(r"(?i)\bcajer\w*\b[^.!?\n]*\b(giro|giros|pagar|pago|pagos|soat|envi\w*|transfer\w*|recarg\w*|consign\w*)\b|"
                           r"\b(giro|giros|pagar|pago|soat|envi\w*|transfer\w*|recarg\w*)\b[^.!?\n]*\bcajer\w*")
_SIN_DATO = re.compile(r"(?i),?\s*(?:aunque|pero|y)?\s*(?:no tiene|no trae|sin)\s+(?:una\s+)?(?:zona|ubicaci[oó]n)\s+"
                       r"(?:espec[ií]fica(?:da)?|indicada|registrada|definida)(?:\s+indicada)?")


NUMEROS_PRIVADOS = {"3166194089"}      # la gerente pidió que no se dé su número (05/11/2026)


def quitar_numeros_privados(ctx: Contexto, t: str) -> str:
    if not any(n in re.sub(r"\D", "", t) for n in NUMEROS_PRIVADOS):
        return t
    ctx.traza.alerta("número privado (gerencia) en la respuesta: se quitó")
    lineas = [l for l in t.split("\n") if not any(n in re.sub(r"\D", "", l) for n in NUMEROS_PRIVADOS)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()


def quitar_afirmaciones_falsas(ctx: Contexto, t: str) -> str:
    """Los cajeros solo sirven para retirar y consultar: «haz el giro / paga el SOAT en el cajero» es inventado.
    Y «aunque no tiene zona especificada» habla de los datos, no del centro comercial."""
    if _SIN_DATO.search(t):
        ctx.traza.alerta("frase sobre un dato que falta («sin zona especificada»): se quitó")
        t = _SIN_DATO.sub("", t)
    if not _CAJERO_FALSO.search(t):
        return t
    ctx.traza.alerta("se le atribuía a los cajeros algo que no hacen (giros/pagos): se quitó la frase")
    out = []
    for linea in t.split("\n"):
        frases = re.split(r"(?<=[.!?])\s+", linea)
        buenas = [f for f in frases if not _CAJERO_FALSO.search(f)]
        if len(buenas) < len(frases):
            buenas = [f for f in buenas if re.search(r"[^\W_]", f)]
            if not buenas:
                continue
        out.append(" ".join(buenas))
    t = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    # «También el punto Paga Fácil…» quedó de primera frase tras quitar la anterior
    t = re.sub(r"(^|\n\n|[!?.]\s+)(Tambi[eé]n|Adem[aá]s),?\s+(\w)", lambda m: m.group(1) + m.group(3).upper(), t, count=1)
    return t


_INDICACION = re.compile(r"(?i)\b(a la (?:derecha|izquierda)|gir(?:ar|a|as|es|e|ando)\b|a (?:pocos|unos) (?:metros|pasos)|"
                        r"al fondo|todo (?:derecho|recto)|siguiendo (?:recto|derecho)|mismo pasillo|pasillo de llegada|"
                        r"ver[aá]s (?:la|el|un|una) (?:se[ñn]al|letrero|aviso)|frente a|justo (?:al lado|enfrente|frente)|"
                        r"junto a|subiendo|bajando por|ruta \d+|rotonda|parque central)\b")


def quitar_indicaciones_inventadas(ctx: Contexto, flujo: str, t: str) -> str:
    """09/12: «cerca de la Torre Empresarial encontrarás uno en el mismo pasillo de llegada… al girar a la derecha
    verás la señal de baños» (inventado; el vigilante lo dejó pasar en la segunda vuelta). Una frase con indicaciones
    de cómo llegar (derecha, izquierda, a pocos metros, frente a…) que NO están en los datos del turno se quita."""
    if flujo in ("locales", "torre_medica", "cine", "domicilios") or not _INDICACION.search(t or ""):
        return t
    datos = _texto_de_los_datos(ctx)
    out, quitadas = [], []
    for linea in t.split("\n"):
        if "de paso" in normalizar(linea):
            out.append(linea)
            continue
        piezas = re.split(r"((?<=[.!?])\s+|,\s+(?=y\s)|;\s+)", linea)    # frases y «…, y …» con su separador
        buenas, hubo = "", False
        for i in range(0, len(piezas), 2):
            f, sep = piezas[i], (piezas[i - 1] if i else "")
            malas = [m.group(0) for m in _INDICACION.finditer(f) if normalizar(m.group(0)) not in datos]
            if malas:
                quitadas.extend(malas)
                hubo = True
                continue
            buenas += (sep if buenas else "") + f
        if hubo:
            buenas = buenas.strip()
            if not re.search(r"[^\W_]", buenas):
                continue
            if buenas and buenas[-1] not in ".!?…🙌😊":
                buenas = buenas.rstrip(",;: ") + "."
        out.append(buenas if hubo else linea)
    if not quitadas:
        return t
    nuevo = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    if len(re.sub(r"\W", "", nuevo)) < 15:          # sin nada útil: mejor no tocar que dejar vacío
        return t
    ctx.traza.alerta(f"indicaciones para llegar que no están en los datos: se quitó la frase ({quitadas[:4]})")
    return nuevo


ZONAS = ["Plaza Principal", "Segundo Piso", "Plazoleta Dunas", "Plazoleta de Comidas La Ceiba", "Plazoleta La Ceiba", "Plazoleta Guanentá",
         "Paseo de la Cruz", "Paseo San Gil", "Paseo Chicamocha", "Dunas Club Bar", "Lobby Torre Empresarial",
         "Zona de Parqueaderos"] + [f"Pasillo {p}" for p in PASILLOS]


def quitar_zonas_inventadas(ctx: Contexto, flujo: str, t: str) -> str:
    """10/12: «El Teatrino está en el segundo piso, dentro de la zona *Plaza Principal*» (los datos no dicen la
    zona). Fuera de las fichas de locales, una zona que no está en los datos del turno ni en el mensaje se quita."""
    if flujo in ("locales", "torre_medica", "cine", "domicilios") or not t:
        return t
    datos = _texto_de_los_datos(ctx) + " " + normalizar(getattr(ctx, "mensaje", "") or "")
    datos += " punto de informacion pasillo barichara"      # dato fijo (persona): el Punto de Información
    quitadas = []
    for z in sorted(ZONAS, key=len, reverse=True):
        if normalizar(z) in datos or normalizar(z) not in normalizar(t):
            continue
        patron = re.compile(r"(?i),?\s*(?:dentro de|en|cerca de|junto a|al lado de|por)\s+(?:la\s+|el\s+)?(?:zona\s+)?\*?"
                            + re.escape(z).replace(r"\ ", r"\s+") + r"\*?")
        lineas = []
        for l in t.split("\n"):
            if "de paso" not in normalizar(l):
                l2 = patron.sub("", l)
                if l2 != l:
                    quitadas.append(z)
                l = l2
            lineas.append(l)
        t = "\n".join(lineas)
    if quitadas:
        ctx.traza.alerta(f"zona que no está en los datos (se quitó): {sorted(set(quitadas))}")
    return t


_UNICO = [
    # «En El Puente el único restaurante que tiene perros calientes es:» → «En El Puente un restaurante que…»
    (re.compile(r"(?i)\b(el|la)\s+únic[oa]s?\s+(restaurante|local|lugar|sitio|punto|almac[eé]n|negocio)\b"), r"un \2"),
    (re.compile(r"(?i)\b(el|la)\s+únic[oa]s?\s+(tienda|opci[oó]n|cafeter[ií]a|helader[ií]a|zapater[ií]a)\b"), r"una \2"),
    (re.compile(r"(?i)\b(los|las)\s+únic[oa]s\s+(restaurantes|locales|lugares|sitios|tiendas|opciones)\b"), r"\1 \2"),
    (re.compile(r"(?i)\bes\s+(el|la)\s+únic[oa]\s+que\b"), "es un local que"),
    (re.compile(r"(?i)\búnicamente\s+"), ""),
    (re.compile(r"(?i)\bsolo\s+(?=en\s+\*)"), ""),
    (re.compile(r"(?i)\bsolamente\s+(?=en\s+\*)"), ""),
]


def quitar_exclusividad(ctx: Contexto, t: str) -> str:
    """15/12 (asistente del centro comercial): «el único restaurante que tiene perros calientes es HAMBURGO 1718»
    y Mero Merito también vende. Una búsqueda que trae un local no prueba que sea el único. Se quita la
    exclusividad, salvo que los datos del turno la digan («el único punto de distribución en Santander»)."""
    if not t or not re.search(r"(?i)únic|solo en \*|solamente en \*", t):
        return t
    if "unic" in _texto_de_los_datos(ctx):
        return t
    nuevo = t
    for patron, cambio in _UNICO:
        nuevo = patron.sub(lambda m, c=cambio: m.expand(c)[:1].upper() + m.expand(c)[1:]
                           if m.group(0)[:1].isupper() else m.expand(c), nuevo)
    if nuevo != t:
        # «Solo en *X*…» → «en *X*…»: mayúscula si quedó al comienzo de la frase
        nuevo = re.sub(r"(^|\n|[.!?]\s+|¡)(en|lo)\b(?=\s)", lambda m: m.group(1) + m.group(2).capitalize(), nuevo)
        ctx.traza.alerta("la respuesta afirmaba que un local es el único (no lo dicen los datos): se quitó")
    return nuevo


def promos_del_local_completas(ctx: Contexto, flujo: str, t: str) -> str:
    """16/12: «¿qué hay en Jumbo?» → Jumbo tenía dos promociones hoy y la respuesta nombró una. Si a la ficha de un
    local le falta alguna de sus promociones de hoy, el código agrega la línea con las que faltan."""
    if flujo != "locales" or not t:
        return t
    promos = []
    for p in getattr(getattr(ctx, "traza", None), "pasos", []) or []:
        if p.get("paso") == "datos_reunidos" and isinstance(p.get("detalle"), dict):
            promos = (p["detalle"].get("hechos") or {}).get("promociones_vigentes_de_este_local") or promos
    titulos = [x.get("titulo") for x in promos if isinstance(x, dict) and x.get("titulo")]
    if not titulos:
        return t
    plano = normalizar(t)
    faltan = [x for x in titulos if normalizar(re.sub(r"^[^:]{2,40}:\s*", "", x))[:28] not in plano]
    if not faltan or len(faltan) == len(titulos) and len(titulos) > 3:
        return t
    linea = ("También hoy: " if re.search(r"(?i)promoci", t) else "Promociones de hoy: ") + " · ".join(f"*{x}*" for x in faltan)
    lineas = t.split("\n")
    i = next((k for k, l in enumerate(lineas) if normalizar(l).startswith(("de paso", "🛍️ de paso"))), None)
    if i is None:
        i = next((k for k in range(len(lineas) - 1, -1, -1) if "?" in lineas[k]), len(lineas))
    lineas.insert(i, linea + "\n")
    ctx.traza.alerta(f"faltaban promociones del local en la respuesta: {faltan}")
    return "\n".join(lineas)


_LINK_MD = re.compile(r"\[([^\]\n]{1,60})\]\((https?://[^)\s]+)\)")


def sin_links_markdown(t: str) -> str:
    """WhatsApp no muestra «[WhatsApp](https://wa.me/…)»: se deja «WhatsApp: https://wa.me/…» (10/12, Tennis)."""
    return _LINK_MD.sub(lambda m: m.group(2) if normalizar(m.group(1)) in normalizar(m.group(2))
                        else f"{m.group(1)}: {m.group(2)}", t or "")


_SALUDO_INICIAL = re.compile(r"^\s*¡?\s*(?:[Hh]ola|[Bb]uenas(?: tardes| noches)?|[Bb]uenos d[ií]as)\b\s*,?\s*"
                             r"(?:[A-ZÁÉÍÓÚÑ][\wáéíóúñ]*)?\s*[!¡.,]*\s*(?:[😊👋🙌]\s*)?")


def quitar_saludo_repetido(ctx: Contexto, t: str) -> str:
    """Con la conversación en curso no se vuelve a saludar («¡Hola, Edgar!» en el décimo mensaje)."""
    if getattr(ctx, "sesion_nueva", True) or not getattr(ctx, "historial", None):
        return t
    m = _SALUDO_INICIAL.match(t)
    resto = t[m.end():] if m and m.end() > 0 else ""
    if not m or m.end() == 0 or len(resto.strip()) < 20:
        return t
    ctx.traza.alerta("saludo repetido con la conversación en curso: se quitó")
    resto = resto.lstrip()
    return resto[:1].upper() + resto[1:]


def _nucleo_piso(frase: str) -> str:
    t = normalizar(frase)
    t = re.sub(r"^(?:en el|en|del|el)\s+", "", t.strip(" ()"))
    return t.strip()


def _pisos_de_locales_nombrados(ctx, texto: str) -> set:
    """Pisos que dicen los datos (descripción, zona, piso) de los locales que nombra la respuesta."""
    try:
        from ..conocimiento.catalogo import locales
        nt = normalizar(texto)
        out = set()
        for l in locales(ctx.db):
            if len(l.nombre) > 3 and normalizar(l.nombre) in nt:
                dato = f"{l.descripcion or ''} {l.zona or ''} {l.piso or ''}"
                for m in list(_PISO.finditer(dato)) + list(_PISO_ORDINAL.finditer(dato)):
                    out.add(_nucleo_piso(m.group(0)))
        return out
    except Exception:
        return set()


def _zonas_con_piso(ctx) -> set:
    """Zonas oficiales (las del dato «zona» de cada local) que nombran un piso: «3er Piso», «Cajasan Local 301»."""
    try:
        from ..conocimiento.catalogo import locales
        return {l.zona for l in locales(ctx.db) if l.zona and (_PISO.search(l.zona) or _PISO_ORDINAL.search(l.zona))}
    except Exception:
        return set()


def sin_whatsapp_de_solo_llamadas(ctx: Contexto, t: str) -> str:
    """18/12 (Mercagan): «el número es solo para llamadas, no reciben WhatsApp; no enviar link de WhatsApp».
    Si la respuesta trae un link wa.me de un local así, se cambia por el número para llamar."""
    if "wa.me/" not in t:
        return t
    try:
        from ..conocimiento.catalogo import locales
        solo = [l for l in locales(ctx.db) if l.solo_llamadas and l.fijo]
    except Exception:
        return t
    for l in solo:
        d = solo_digitos(l.telefono)
        patron = re.compile(rf"(?:WhatsApp:?\s*)?https?://wa\.me/(?:57)?{d}\b\S*", re.IGNORECASE)
        if patron.search(t):
            t = patron.sub(f"{l.fijo} (solo llamadas)", t)
            ctx.traza.alerta(f"link de WhatsApp de {l.nombre} quitado: su número es solo para llamadas")
    return t


def revisar_salida(ctx: Contexto, r: Respuesta) -> Respuesta:
    t = r.texto or ""
    t = _ID_INTERNO.sub("", t)
    if re.search(r"(?i)[\{\[][^\}\]\n]{0,60}?\blista?\b[^\}\]\n]{0,80}[\}\]]", t):   # marca de lista que quedó suelta
        ctx.traza.alerta("marca de lista suelta en el texto: se quitó")
        t = re.sub(r"(?i)[ \t]*[\{\[][^\}\]\n]{0,60}?\blista?\b[^\}\]\n]{0,80}[\}\]][ \t]*", "", t)
    if r.flujo != "conversacion" and re.search(r"\{[^{}\n]{3,500}\}", t):
        # el modelo a veces escribe su propia "lista" entre llaves ({DERMATO INTEGRAL – piso ? …}) además de la
        # que pone el sistema: en WhatsApp las llaves nunca son texto válido
        ctx.traza.alerta("texto entre llaves inventado por el modelo: se quitó")
        t = re.sub(r"[ \t]*\{[^{}\n]{3,500}\}", "", t)
        t = re.sub(r":\s*\.", ":", t)
    t = formato_whatsapp(t)
    t = quitar_saludo_repetido(ctx, t)
    t = quitar_afirmaciones_falsas(ctx, t)
    try:        # 27/11: «no lo tengo registrado» suena a que la administración no cargó el dato
        from ..conocimiento.no_encontrado import suavizar
        t = suavizar(t)
    except Exception:
        pass
    t = quitar_numeros_privados(ctx, t)
    t = quitar_indicaciones_inventadas(ctx, r.flujo, t)
    t = quitar_zonas_inventadas(ctx, r.flujo, t)
    t = quitar_exclusividad(ctx, t)
    t = promos_del_local_completas(ctx, r.flujo, t)
    t = sin_links_markdown(t)
    t = sin_whatsapp_de_solo_llamadas(ctx, t)
    try:
        from ..flujos.locales import quitar_rubros_como_lugar
        t = quitar_rubros_como_lugar(ctx, t)       # «la zona de Entidades Financieras» (lo decía también servicios)
    except Exception:
        pass

    habla_de_torre = bool(re.search(r"(?i)torre\s+(m[eé]dica|empresarial)", t))
    if r.flujo != "torre_medica" and not habla_de_torre and (_PISO.search(t) or _PISO_ORDINAL.search(t)):
        # 26/11: la zona OFICIAL de un local puede ser un piso («3er Piso» de Parque Cajasan): esa no se toca.
        # Antes se borraba y quedaba «está en la zona ** del centro comercial» y «• PARQUE CAJASAN —».
        guardadas = {}
        for i, z in enumerate(sorted(_zonas_con_piso(ctx), key=len, reverse=True)):
            marca = f"\x00{i}\x00"
            t, n = re.subn(re.escape(z), marca, t, flags=re.I)
            if n:
                guardadas[marca] = z
        if _PISO.search(t) or _PISO_ORDINAL.search(t):
            # 27/11: «¿En qué piso está el pádel?» → su descripción dice «rooftop (sexto piso…)» y se borraba («está en
            # el rooftop,,»). Un piso que dicen los datos del local que se nombra se deja.
            del_dato = _pisos_de_locales_nombrados(ctx, t)
            datos_txt = _texto_de_los_datos(ctx)
            quitados = []

            def _quitar(m):
                nucleo = _nucleo_piso(m.group(0))
                if nucleo and (nucleo in del_dato or nucleo in datos_txt):
                    return m.group(0)
                quitados.append(m.group(0))
                return ""
            t = _PISO_ORDINAL.sub(_quitar, _PISO.sub(_quitar, t))
            if quitados:
                ctx.traza.alerta(f"se quitó mención de piso/nivel: {quitados}")
            t = re.sub(r"[ \t]*,[ \t]*,", ",", t)
            t = re.sub(r"[ \t]+([,;])", r"\1", t)
            if quitados:      # «está en el ** del centro comercial» (se quitó lo que iba en negrita)
                t = re.sub(r"(?i)(?:\b(?:en el|en la|en|el|la)[ \t]+)?(?<=\s)\*[ \t]*\*(?=[\s.,;])", "", t)
                t = re.sub(r"(?<=\S)[ \t]{2,}", " ", t)
        for marca, z in guardadas.items():
            t = t.replace(marca, z)

    # links de WhatsApp de mentira (el modelo copió un ejemplo "57XXXXXXXXXX")
    if re.search(r"wa\.me/\S*[xX]{3,}", t):
        ctx.traza.alerta("link de WhatsApp de relleno (XXXX): se quitó la línea")
        t = "\n".join(l for l in t.split("\n") if not re.search(r"wa\.me/\S*[xX]{3,}", l)).strip()

    # los links se apartan mientras se revisa el texto: un link con el pedido escrito (?text=…%20…)
    # no debe confundirse con precios, fechas o teléfonos
    numeros_wa = re.findall(r"wa\.me/57(\d{10})", t)
    links: list[str] = []

    def _apartar(m):
        links.append(m.group(0))
        return f"⟦L{len(links) - 1}⟧"
    t = re.sub(r"https?://\S+", _apartar, t)

    t = _corregir_pasillos(ctx, t)
    t = _corregir_nombres(ctx, t)

    validos = _telefonos_validos(r, ctx)
    inventados = set()
    for m in _TELEFONO.findall(t):
        if solo_digitos(m)[-10:] not in validos:
            inventados.add(m)
    for m in numeros_wa:
        if m not in validos:
            inventados.add(m)
    if inventados:
        ctx.traza.alerta(f"número que no está en los datos (se quitó la línea): {sorted(inventados)}")
        def _con_link(l):   # la línea con sus links reales, para buscar el número dentro
            return re.sub(r"⟦L(\d+)⟧", lambda m: links[int(m.group(1))], l)
        lineas = [l for l in t.split("\n") if not any(n in _con_link(l) for n in inventados)]
        t = "\n".join(lineas).strip()

    # precios y porcentajes que no vienen en los datos: el modelo los inventó
    cifras = _cifras_validas(ctx)
    malas = {m for m in _DINERO.findall(t) if _cifra(m) not in cifras}
    if malas:
        ctx.traza.alerta(f"precio o porcentaje que no está en los datos (se quitó la línea): {sorted(malas)}")
        t = "\n".join(l for l in t.split("\n") if not any(m in l for m in malas)).strip()

    # fechas que no vienen en los datos ("hasta el 31 de enero de 2027" sin que la base lo diga)
    validas_f = _fechas_validas(ctx)
    malas_f = [f for f in _fechas(t) if f not in validas_f]
    if malas_f:
        ctx.traza.alerta(f"fecha que no está en los datos (se quitó la línea): {malas_f}")
        lineas = []
        for l in t.split("\n"):
            if not any(f not in validas_f for f in _fechas(l)):
                lineas.append(l)
        t = "\n".join(lineas).strip()

    t = re.sub(r"⟦L(\d+)⟧", lambda m: links[int(m.group(1))], t)   # se devuelven los links
    if malas or malas_f or inventados:
        t = _sin_titulos_vacios(_sin_entradas_colgando(t))

    faltantes = [n for n in r.meta.get("lista_equidad", []) if normalizar(n) not in normalizar(t)]
    if faltantes:
        ctx.traza.alerta(f"equidad: faltaban {len(faltantes)} locales en la lista; se agregaron")
        extra = r.meta.get("lineas_equidad", {})
        t += "\n" + "\n".join(extra.get(n, f"• *{n}*") for n in faltantes)

    if r.flujo == "emergencia_queja" and r.meta.get("tipo") == "emergencia":
        n = normalizar(t)
        if "barichara" not in n or LINEA_MALL not in solo_digitos(t) or "seguridad" not in n:
            ctx.traza.alerta("emergencia sin los tres contactos obligatorios: se agregó el bloque fijo")
            t = (t + "\n\n" + mensajes.texto("emergencia")).strip()

    if not t.strip():
        ctx.traza.alerta("respuesta vacía: se usó el mensaje de error técnico")
        t = mensajes.texto("error_tecnico")
    r.texto = t
    return r