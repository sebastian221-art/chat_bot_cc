"""
La ÚNICA regla de promociones de Any 2.0 (en el sistema viejo había cuatro que se pisaban).

Pedido del centro comercial: cada respuesta promociona una novedad vigente (evento, sorteo
o promoción), rotando para que TODAS se muestren. Los parámetros están en datos/reglas.yaml
(temas sin promo, tope por sesión, espaciado, primer mensaje).

Cómo funciona:
  1. elegir(): antes del flujo, decide en código SI va promo y CUÁL:
     la de mayor prioridad entre las vigentes que aún no se mostraron en la sesión
     (a igual prioridad, la más próxima). Si ya se mostraron todas, la que se mostró hace más.
  2. La IA la menciona "de pasada", en una línea al final, con los datos que recibe.
  3. asegurar(): después del flujo, si la IA no la mencionó, se agrega una línea con sus datos
     reales. Así se cumple SIEMPRE, sin inventar nada. Se registra en promotions_shown.
"""
from __future__ import annotations

import re

import os
from datetime import date, timedelta, timezone

import yaml

from ..config import cfg
from ..conocimiento.texto import normalizar
from ..conocimiento.vigencia import fecha_inicio, vigente

_RUTA = os.path.join(os.path.dirname(__file__), "..", "datos", "reglas.yaml")
_reglas: dict | None = None


def reglas() -> dict:
    global _reglas
    if _reglas is None:
        with open(_RUTA, encoding="utf-8") as f:
            _reglas = (yaml.safe_load(f) or {}).get("promociones", {})
    return _reglas


def recargar():
    global _reglas
    _reglas = None


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


FIJOS = ["Punto de Información", "Centro Comercial El Puente", "El Puente", "Plazoleta de Comidas La Ceiba"]


def suavizar(texto: str, nombres: list[str]) -> str:
    """Palabras escritas EN MAYÚSCULAS en el panel → minúscula normal, respetando nombres de locales
    ("JUMBO" → "Jumbo") y siglas cortas (VIP, EPS, 2D)."""
    if not texto:
        return texto
    import re
    propios = {n.lower(): (n.capitalize() if n.isupper() else n) for n in nombres if len(n) >= 3}

    siglas = {"VIP", "EPS", "PSE", "SOAT", "ATM", "IVA", "NIT", "QR", "CC"}
    todas = re.findall(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]{2,}", texto)
    gritado = bool(todas) and sum(w.isupper() for w in todas) / len(todas) >= 0.3

    def palabra(m):
        w = m.group(0)
        if not w.isupper() or w in siglas or (len(w) <= 3 and not gritado):
            return w
        return propios.get(w.lower(), w.lower())
    t = re.sub(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñü]+", palabra, texto)
    for f in FIJOS + [n for n in nombres if " " in n]:
        t = re.sub(rf"(?i)\b{re.escape(f)}\b", f, t)
    t = re.sub(r"(^|[.!?¡¿]\s*)([a-záéíóúñ])", lambda m: m.group(1) + m.group(2).upper(), t)
    return t.replace("!.", "!").replace("?.", "?")


def vigentes(db, hoy: date) -> list[tuple]:
    """[(entity_type, id, prioridad, fecha_orden, datos)] de todo lo que se puede promocionar hoy."""
    from models.event import Event
    from models.marketing import Marketing
    from models.raffle import Raffle
    out = []
    try:
        from ..conocimiento.catalogo import locales
        nombres = [l.nombre for l in locales(db)]
    except Exception:
        nombres = []
    from ..flujos.eventos import es_programacion_del_mall
    for e in db.query(Event).all():
        if es_programacion_del_mall(e):
            continue        # el programador del mes no se ofrece «de pasada»: ya lo son sus eventos uno por uno
        if vigente(e.date, hoy):
            ini = fecha_inicio(e.date)
            cuando = None
            fecha_txt = e.date
            if not ini:
                from ..conocimiento.vigencia import recurrencia
                rec = recurrencia(e.date, e.description)
                if rec:      # "La Santa Misa": todos los domingos (solo es "hoy" si hoy es domingo)
                    fecha_txt = rec[0][0].upper() + rec[0][1:]
                    cuando = "hoy" if hoy.weekday() in rec[1] else rec[0]
            if ini:
                dias = (ini - hoy).days
                cuando = "hoy" if dias == 0 else ("mañana" if dias == 1 else (f"en {dias} días" if dias > 1 else "en curso"))
            out.append(("event", e.id, e.priority or 3, ini or hoy + timedelta(days=365),
                        {"tipo": "evento", "nombre": e.name, "fecha": fecha_txt, "hora": e.time, "lugar": e.location,
                         "cuando": cuando}))
    for r in db.query(Raffle).filter(Raffle.active.is_(True)).all():
        if vigente(r.end_date, hoy):
            out.append(("raffle", r.id, r.priority or 3, hoy,
                        {"tipo": "sorteo", "nombre": r.name, "premio": suavizar(r.prize, nombres), "hasta": r.end_date}))
    from ..conocimiento.vigencia import recurrencia
    for m in db.query(Marketing).filter(Marketing.active.is_(True)).all():
        rec = recurrencia(m.title, m.description)
        if rec and hoy.weekday() not in rec[1]:
            continue        # «Jueves de Juguetería» (Jumbo) solo se ofrece de pasada el jueves
        if vigente(m.valid_until, hoy):
            out.append(("marketing", m.id, m.priority or 3, hoy,
                        {"tipo": "promocion", "nombre": m.title, "detalle": suavizar(_corto(m.description or "", 160), nombres),
                         "hasta": m.valid_until}))
    return out


def _veces_hoy(db, ahora) -> dict:
    """Cuántas veces se mostró hoy cada novedad, sumando todos los clientes."""
    from models.promotion_shown import PromotionShown
    inicio = _utc(ahora) - timedelta(hours=24)
    veces: dict = {}
    try:
        for m in db.query(PromotionShown).filter(PromotionShown.shown_at >= inicio).all():
            veces[(m.entity_type, m.entity_id)] = veces.get((m.entity_type, m.entity_id), 0) + 1
    except Exception:
        db.rollback()
    return veces


def elegir(ctx, flujo: str) -> dict | None:
    rg = reglas()
    if flujo in set(rg.get("flujos_sin_promo") or []):
        return None
    if ctx.sesion_nueva and not rg.get("en_primer_mensaje", True):
        return None
    from models.promotion_shown import PromotionShown
    db = ctx.db
    inicio = _utc(ctx.ahora) - timedelta(hours=cfg().sesion_horas)
    mostradas = [m for m in db.query(PromotionShown).filter(PromotionShown.phone_number == ctx.telefono[:20]).all()
                 if m.shown_at and _utc(m.shown_at) >= inicio]
    if len(mostradas) >= int(rg.get("tope_por_sesion", 12)):
        return None
    espaciado = int(rg.get("espaciado_mensajes", 0))
    if espaciado and mostradas:
        ultima = max(_utc(m.shown_at) for m in mostradas)
        turnos = [t for t in ctx.historial if t.rol == "user" and t.cuando][-espaciado:]
        if turnos and ultima >= _utc(turnos[0].cuando):
            return None
    candidatos = vigentes(db, ctx.ahora.date())
    if not candidatos:
        return None
    vistas = {}
    for m in mostradas:
        clave = (m.entity_type, m.entity_id)
        vistas[clave] = max(vistas.get(clave, _utc(m.shown_at)), _utc(m.shown_at))
    nuevas = [c for c in candidatos if (c[0], c[1]) not in vistas]
    if nuevas:
        # Rotación pareja ENTRE clientes: primero la que menos se ha mostrado hoy en todo el centro
        # comercial; a igual cantidad, la de mayor prioridad y luego la más próxima.
        hoy_veces = _veces_hoy(db, ctx.ahora) if rg.get("rotar_entre_clientes", True) else {}
        elegida = sorted(nuevas, key=lambda c: (hoy_veces.get((c[0], c[1]), 0), -c[2], c[3]))[0]
    elif rg.get("repetir_cuando_se_acaben", True):
        elegida = sorted(candidatos, key=lambda c: vistas[(c[0], c[1])])[0]
    else:
        return None
    tipo, id_, _, _, datos = elegida
    return {"entity_type": tipo, "entity_id": id_, "datos": {k: v for k, v in datos.items() if v}}


def _corto(t: str, n: int) -> str:
    """Corta en una frase o palabra completa (27/11: «Todo hasta el 30 de no (hasta el 30/11/2026)»)."""
    t = " ".join(t.split())
    if len(t) <= n:
        return t
    frase = t[:n].rsplit(". ", 1)[0]
    if len(frase) >= n * 0.5:
        return frase.rstrip(".") + "."
    return t[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def linea(datos: dict) -> str:
    """Línea de respaldo con los datos reales (solo si la IA no la mencionó)."""
    n = datos.get("nombre", "")
    if datos.get("tipo") == "evento":
        detalle = " · ".join(x for x in [datos.get("fecha"), datos.get("hora"), datos.get("lugar")] if x)
        return f"🎉 De paso: *{n}*" + (f" — {detalle}" if detalle else "")
    if datos.get("tipo") == "sorteo":
        premio = datos.get("premio") or ""
        etiqueta = "" if premio.lower().startswith(("por cada", "cada ", "por compras")) else "premio: "
        partes = [f"{etiqueta}{premio}" if premio else "", f"hasta el {datos['hasta']}" if datos.get("hasta") else ""]
        detalle = ", ".join(p for p in partes if p)
        return f"🎁 De paso: participa en *{n}*" + (f" — {detalle}" if detalle else "")
    detalle = datos.get("detalle", "")
    hasta = f" (hasta el {datos['hasta']})" if datos.get("hasta") else ""
    return f"🛍️ De paso: *{n}*" + (f" — {detalle}" if detalle else "") + hasta


def asegurar(ctx, promo: dict, texto: str) -> tuple[str, bool]:
    """Garantiza que la novedad aparezca y la registra. Devuelve (texto, agregada_por_codigo)."""
    def _plano(x: str) -> str:      # "20% OFF" y "20 % off" son lo mismo
        return re.sub(r"[^a-z0-9]", "", normalizar(x))
    nombre = _plano(promo["datos"].get("nombre", ""))
    agregada = False
    if nombre and nombre not in _plano(texto):
        # 27/11: el redactor escribe su propio «De paso: Black en STOP JEANS – hasta 50 %…» (resumido) y el código
        # agregaba otro debajo: dos «De paso» seguidos. Si ya hay un «De paso» que nombra la misma novedad, se deja;
        # si nombra otra cosa, se cambia por la línea con los datos reales.
        claves = {w for w in normalizar(promo["datos"].get("nombre", "")).split() if len(w) > 3}
        lineas = texto.split("\n")
        de_paso = [i for i, l in enumerate(lineas) if "de paso" in normalizar(l)]
        def _coincide(l):
            palabras = set(normalizar(l).split())
            return claves and len(claves & palabras) >= max(1, round(len(claves) * 0.5))
        if de_paso and any(_coincide(lineas[i]) for i in de_paso):
            pass
        else:
            if de_paso:
                lineas = [l for i, l in enumerate(lineas) if i not in de_paso]
            texto = ("\n".join(lineas).rstrip() + "\n\n" + linea(promo["datos"])).strip()
            texto = re.sub(r"\n{3,}", "\n\n", texto)
            agregada = True
    from models.promotion_shown import PromotionShown
    try:
        ctx.db.add(PromotionShown(phone_number=ctx.telefono[:20], entity_type=promo["entity_type"],
                                  entity_id=promo["entity_id"], shown_at=_utc(ctx.ahora)))
        ctx.db.commit()
    except Exception:
        ctx.db.rollback()
    return texto, agregada