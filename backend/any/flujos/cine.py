"""
Flujo cine (Cinelandia Múltiplex): cartelera, una película, boletas, tarifas y confitería.
Todo sale de la base (cine_funciones + bloques de tarifas/confitería del local del cine).
Compra: siempre el link oficial y la taquilla; nunca se inventan pasos.
"""
from __future__ import annotations

import re

from ..conocimiento import cine_datos as cd
from ..conocimiento.fotos import foto_principal
from ..conocimiento.texto import normalizar
from ..nucleo import mensajes
from ..nucleo.tipos import Adjunto, Contexto
from .base import Datos, Flujo


VIGENCIA_DIAS = 6
_HH = re.compile(r"\b(\d{1,2}):(\d{2})\s*([ap])\.?\s*m\b", re.I)


def _horas(t: str) -> list[str]:
    return [f"{int(h)}:{m} {ap.upper()}M" for h, m, ap in _HH.findall(t or "")]


def _clave_peli(t: str) -> str:
    return " ".join(w for w in re.findall(r"[a-z0-9]+", normalizar(t or "")) if len(w) >= 4)[:24]


def linea_pelicula(p: dict) -> str:
    return (f"• *{p['titulo']}*" + (" *(estreno)*" if p.get("estreno") else "") + " – " +
            (p.get("funciones") or "").replace("; ", " · "))


def horarios_exactos(texto: str, cartelera, ctx=None) -> str:
    if not texto or not isinstance(cartelera, list) or not any(p.get("funciones") for p in cartelera):
        return texto
    lineas = texto.split("\n")
    nombradas = 0
    faltan = []
    for p in cartelera:
        if not p.get("funciones"):
            continue
        clave = _clave_peli(p["titulo"])
        i = next((k for k, l in enumerate(lineas) if clave and clave in _clave_peli(l)), None)
        if i is None:
            faltan.append(p)
            continue
        nombradas += 1
        if not _horas(lineas[i]):
            continue            # la línea nombra la película sin horas (las horas van en otra frase): no se toca
        if sorted(set(_horas(lineas[i]))) != sorted(set(_horas(p["funciones"]))) or \
                ("3D" in p["funciones"] and "3D" not in lineas[i].upper()):
            lineas[i] = linea_pelicula(p)
            if ctx is not None and hasattr(ctx, "traza"):
                ctx.traza.alerta(f"horarios de «{p['titulo']}» corregidos por código")
    if faltan and nombradas >= 2:          # es la cartelera completa y se saltó alguna película
        ult = max((k for k, l in enumerate(lineas) if l.lstrip().startswith("•")), default=len(lineas) - 1)
        lineas = lineas[:ult + 1] + [linea_pelicula(p) for p in faltan] + lineas[ult + 1:]
    return "\n".join(lineas)     # la cartelera de Cinelandia cambia cada semana: más vieja que esto no se muestra


def _tema(texto: str) -> set:
    t = normalizar(texto)
    temas = set()
    if re.search(r"\b(precio|precios|vale|valen|cuesta|cuestan|cuanto|tarifa|tarifas|boleta|boletas|entrada|entradas|promocion|promociones|descuento|descuentos|2x1|tarjeta|informacion|info)\b", t):
        temas.add("tarifas")
    if re.search(r"\b(comprar|compro|reservar|reserva|boleta|boletas|en linea|online|taquilla)\b", t):
        temas.add("compra")
    if re.search(r"\b(crispetas|palomitas|combo|combos|confiteria|nachos|gaseosa|comida|promocion|promociones)\b", t):
        temas.add("confiteria")
    return temas


class Cine(Flujo):
    nombre = "cine"
    descripcion = "cartelera, horarios de funciones, películas, boletas, tarifas y confitería de Cinelandia"
    temperatura = 0.5
    max_tokens = 700

    async def reunir(self, ctx: Contexto) -> Datos:
        db = ctx.db
        d = ctx.decision
        consulta = (d.consulta if d and d.consulta else ctx.mensaje)
        texto = f"{ctx.mensaje} {consulta} {(d.entidades.get('pelicula') if d else '') or ''}"
        temas = _tema(texto)
        funciones = cd.cartelera(db)
        dias = cd.frescura(db, ctx.ahora) if funciones else None
        vieja = dias is None or dias > VIGENCIA_DIAS      # más de una semana sin actualizar: no se presenta
        horarios_de_hoy = dias == 0
        if vieja:
            funciones = []
        cine = cd.local_cine(db)
        hechos: dict = {
            "cine": {"nombre": cine.nombre if cine else "Cinelandia Múltiplex", "zona": cine.zona if cine else None,
                     "whatsapp": cine.whatsapp if cine else None},
            "compra_de_boletas": {"link_oficial": mensajes.valor("cine_compra_url"), "tambien": "en la taquilla del cine"},
        }
        datos = Datos(hechos=hechos, entidades={"tema": "cine"})
        peli = cd.pelicula_mencionada(funciones, texto)
        recordada = ctx.estado.ultimas_entidades.get("pelicula")
        pide_toda = re.search(r"\b(peliculas|cartelera|todas|mas pelis|otras|unica|que (mas )?hay|que dan|que pasan)\b",
                              normalizar(ctx.mensaje))
        if not peli and recordada and d and d.es_seguimiento and not pide_toda:
            peli = next((f for f in funciones if f.title == recordada), None)
        if funciones and not horarios_de_hoy:
            hechos["horarios_no_confirmados"] = (
                f"La cartelera se actualizó por última vez hace {dias} día(s): las películas siguen, pero los "
                "HORARIOS DE HOY no están confirmados. No des horas; di que los horarios de hoy se ven en el link "
                "oficial o en la taquilla.")
        if peli:
            hechos["pelicula"] = {"titulo": peli.title,
                                  "funciones_hoy": (peli.showtimes or "sin horarios cargados") if horarios_de_hoy
                                  else "no confirmados hoy (ver el link oficial)",
                                  "estreno": bool(peli.is_premiere), "sinopsis": (peli.description or "")[:400]}
            datos.entidades["pelicula"] = peli.title
            poster = foto_principal(db, "cine_funcion", peli.id, orden=("poster", "otra"))
            if poster:
                datos.adjuntos.append(Adjunto(tipo="imagen", url=poster, leyenda=peli.title))
        elif not temas or "cartelera" in normalizar(texto) or re.search(r"pel[ií]cula", texto, re.I):
            if not vieja:
                hechos["cartelera_es_de"] = (f"hoy, {ctx.ahora:%d/%m/%Y} (los horarios de otros días no están cargados)"
                                             if horarios_de_hoy else "la semana en curso (horarios de hoy sin confirmar)")
            hechos["cartelera"] = [{"titulo": f.title, "estreno": bool(f.is_premiere),
                                    **({"funciones": f.showtimes or ""} if horarios_de_hoy else {})}
                                   for f in funciones] or ("la cartelera no está actualizada en este momento: que la "
                                                           "consulte en el link oficial" if vieja else
                                                           "la cartelera no está cargada en este momento")
            # UN póster de referencia (el primer estreno, si hay), no uno por película (pedido 11/11)
            for f in sorted(funciones, key=lambda x: not x.is_premiere):
                poster = foto_principal(db, "cine_funcion", f.id, orden=("poster", "otra"))
                if poster:
                    datos.adjuntos.append(Adjunto(tipo="imagen", url=poster, leyenda=f.title))
                    hechos["imagen"] = (f"se adjunta UN póster de referencia: el de «{f.title}». No digas que envías "
                                        f"los pósters de las demás.")
                    break
        nombre_peli = d.entidades.get("pelicula") if d else None
        if vieja:
            hechos["cartelera_no_actualizada"] = ("La cartelera de esta semana todavía no se ha actualizado: no digas qué "
                                                  "películas hay ni sus horarios, ni que una película no está; manda al "
                                                  "link oficial o a la taquilla.")
        elif nombre_peli and not peli:
            hechos["pelicula_pedida_no_esta_en_cartelera"] = nombre_peli
        if "tarifas" in temas or "compra" in temas:
            hoy = cd.tarifas_del_dia(db, ctx.ahora)
            hechos["tarifas_de_hoy"] = hoy or "no tengo las tarifas cargadas"
            hechos["nota_tarifas"] = "precios de compra en la web; en taquilla pueden variar"
        if "confiteria" in temas:
            hechos["confiteria"] = cd.confiteria(db) or "no tengo la confitería cargada"
        # Promociones del cine cargadas en el panel (2x1…): antes decía «no hay promociones» y el «De paso» sí la traía
        try:
            from .sorteos_promos import ficha_promo, promos_vigentes
            from ..conocimiento.texto import normalizar as _n
            cine = hechos.get("cine", {}).get("nombre", "")
            promos = [ficha_promo(db, m) for m in promos_vigentes(db, ctx.ahora.date())
                      if re.search(r"\bcine|cinelandia|pelicula", _n(f"{m.title} {m.description or ''}"))
                      or (cine and ficha_promo(db, m).get("local") == cine)]
            if promos:
                hechos["promociones_del_cine"] = promos
        except Exception:
            pass
        return datos

    def componer(self, ctx, datos, texto):
        """01/12: la cartelera la redacta la IA, pero los horarios los revisa el código. Si la línea de una película
        no trae exactamente sus horas (faltó la función 3D de Hechizo, o se le pegaron horas de otra), se cambia por
        la línea armada con los datos; si una película falta, se agrega."""
        texto = re.sub(r"(?i)m[uú]ltiple\s+x\b", "Múltiplex", texto or "")      # se coló «Múltiple x»
        if datos.hechos.get("pelicula") and datos.hechos["pelicula"].get("funciones_hoy"):
            p = datos.hechos["pelicula"]
            texto = horarios_exactos(texto, [{"titulo": p["titulo"], "funciones": p["funciones_hoy"],
                                              "estreno": p.get("estreno")}], ctx)
        return horarios_exactos(texto, datos.hechos.get("cartelera"), ctx)

    def respaldo(self, ctx, datos):
        return (f"Las boletas de Cinelandia se compran en taquilla o en 👉 {mensajes.valor('cine_compra_url')}")