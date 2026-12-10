"""
Flujo eventos: actividades del centro comercial (concursos, carreras, festivales, misa…).
Solo eventos vigentes según la fecha del contexto. La inscripción se explica SOLO con lo que
dice la descripción del evento; si no lo dice, se da la línea del centro comercial.
"""
from __future__ import annotations

import re

from ..conocimiento.fotos import foto_principal
from ..conocimiento.texto import normalizar, palabras
from ..conocimiento.vigencia import dias_para, fecha_inicio, vigente
from ..nucleo.tipos import Adjunto, Contexto
from .base import Datos, Flujo


def eventos_vigentes(db, hoy) -> list:
    from models.event import Event
    evs = [e for e in db.query(Event).all() if vigente(e.date, hoy)]
    # primero los que tienen fecha (por fecha), luego los recurrentes ("todos los domingos")
    return sorted(evs, key=lambda e: (fecha_inicio(e.date) is None, fecha_inicio(e.date) or hoy, e.name))


def es_programacion_del_mall(e) -> bool:
    """01/12: «Programación de diciembre en El Puente» es UN evento con todas las actividades del mes (una por línea,
    como el programa de la Casa del Libro) y el programador completo como afiche. En las preguntas generales («¿qué
    eventos hay?», «¿qué hay en diciembre?») la ÚNICA imagen es ese programador."""
    t = normalizar(getattr(e, "name", "") or "")
    return bool(re.match(r"programacion\b", t) and re.search(r"\bel puente\b|\bcentro comercial\b", t))


def programador_del_mes(db, evs) -> tuple | None:
    """(url, nombre) del programador del mes vigente con afiche, o None."""
    for e in evs:
        if es_programacion_del_mall(e):
            foto = foto_principal(db, "event", e.id, respaldo=e.photo_url)
            if foto:
                return foto, e.name
    return None


_LINEA_ACT = re.compile(r"^\s*[•·]\s*(.+)$")
_DM = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")


def _fechas_de_linea(linea: str, base) -> list:
    """Fechas «dd/mm» o «dd/mm/aaaa» de una línea del programa (el año sale de la fecha del evento)."""
    from datetime import date
    out = []
    for d, m, a in _DM.findall(linea):
        try:
            anio = int(a) + (2000 if a and len(a) == 2 else 0) if a else base.year + (1 if int(m) < base.month else 0)
            out.append(date(anio, int(m), int(d)))
        except ValueError:
            pass
    return out


def titulo_actividad(linea: str) -> str:
    """«• Vie 18/12, 7:00 p. m. — Cheers Runners: …» → «Cheers Runners»."""
    t = linea.split("—", 1)[1] if "—" in linea else linea
    titulo = re.split(r"[:.(]", t.strip(), 1)[0].strip()
    return titulo + "»" if titulo.count("«") > titulo.count("»") else titulo


_LUGAR = re.compile(r"\b[Ee]n (?:la |el )?((?:Plazoleta|Teatrino|Lobby|Paseo|Pasillo|Zona|Auditorio)[^.,;:(]*)")


def _primera_frase(detalle: str) -> str:
    t = re.sub(r"^\s*¡[^!]*!\s*", "", detalle.strip())
    return re.split(r"[.;,!](?=\s|$)", t, 1)[0].strip()


def linea_corta(linea: str, repetidos: set = frozenset()) -> str:
    """01/12: «Mié 02/12 · 5:30 p. m. — Cineforo «Las Bravas»». Una actividad en una línea corta (para listas)."""
    cabeza, _, resto = linea.partition("—") if "—" in linea else ("", "", linea)
    cabeza = re.sub(r",\s*(?=(?:desde las\s*)?\d{1,2}:\d{2})", " · ", cabeza.strip().rstrip(","))
    titulo = titulo_actividad(linea)
    detalle = resto.split(":", 1)[1] if ":" in resto.split("«")[0] else ""
    if "«" not in titulo:
        q = re.search(r"«[^»]{2,50}»", detalle)
        if q and re.search(r"(?i)cineforo|lanzamiento|recital|tertulia|conversatorio|documental|presentaci", titulo):
            titulo += " " + q.group(0)
    if "«" not in titulo and (normalizar(titulo) in repetidos or not re.search(r"\d{1,2}:\d{2}", cabeza)):
        frase = _primera_frase(detalle)     # «Café Total: tostión de café» · «El Latido Millonario: gane $13.000.000…»
        if frase and len(frase) <= 45:
            titulo += ": " + frase[0].lower() + frase[1:] if normalizar(titulo) in repetidos else ": " + frase
    lugar = _LUGAR.search(detalle)
    out = (f"{cabeza} — " if cabeza else "") + titulo
    if lugar and normalizar(lugar.group(1).strip()) not in normalizar(out):
        out += " · " + lugar.group(1).strip()
    return out


def _sin_fechas_pasadas(linea: str, fechas: list, hoy) -> str:
    """«Sáb 05/12, 12/12, 19/12 y 26/12, 6:00 p. m.» el 09/12 → «Sáb 12/12, 19/12 y 26/12, 6:00 p. m.»."""
    futuras = [x for x in fechas if x >= hoy]
    if not futuras or len(futuras) == len(fechas):
        return linea
    cabeza, sep, resto = linea.partition("—")
    ms = list(_DM.finditer(cabeza))
    if len(ms) != len(fechas):
        return linea
    textos = [m.group(0) for m, x in zip(ms, fechas) if x >= hoy]
    lista = textos[0] if len(textos) == 1 else ", ".join(textos[:-1]) + " y " + textos[-1]
    nueva = cabeza[:ms[0].start()] + lista + cabeza[ms[-1].end():]
    return nueva + sep + resto


def actividades(e, hoy) -> list[dict] | None:
    """Un evento con programa (líneas «• …»): cada actividad con su estado calculado por el código, para que no se
    salte ninguna ni se den las que ya pasaron como próximas. None si el evento no tiene programa."""
    lineas = [m.group(1).strip() for m in map(_LINEA_ACT.match, (e.description or "").split("\n")) if m]
    if len(lineas) < 2:
        return None
    inicio, fin = fecha_inicio(e.date) or hoy, None
    from ..conocimiento.vigencia import fecha_final
    fin = fecha_final(e.date) or inicio
    out = []
    titulos = [normalizar(titulo_actividad(ln)) for ln in lineas]
    repetidos = {t for t in titulos if titulos.count(t) > 1}
    for ln in lineas:
        f = _fechas_de_linea(ln, inicio)
        t = normalizar(ln.split("—", 1)[0] if "—" in ln else ln)
        if len(f) >= 3 or (len(f) == 2 and not re.search(r"\b(al|desde|hasta)\b", t)):
            ln = _sin_fechas_pasadas(ln, f, hoy)     # 09/12: «Sáb 05/12, 12/12…» seguía diciendo el 05/12
            f = [x for x in f if x >= hoy] or f
        if not f:
            estado = "vigente"
        else:
            if len(f) == 1 and re.search(r"\bdesde\b", t):
                desde, hasta = f[0], fin
            elif len(f) == 1 and re.search(r"\bhasta\b", t):
                desde, hasta = inicio, f[0]
            elif len(f) == 2 and re.search(r"\bal\b", t):
                desde, hasta = min(f), max(f)
            else:
                desde, hasta = None, None
            if desde and re.search(r"\b(desde|hasta)\b", t):     # «hasta el 31/01»: vigente, no «HOY»
                estado = "ya pasó" if hasta < hoy else ("vigente" if desde <= hoy else "próxima")
            elif desde:
                estado = "ya pasó" if hasta < hoy else ("hoy" if desde <= hoy else "próxima")
            else:
                estado = "ya pasó" if max(f) < hoy else ("hoy" if hoy in f else "próxima")
        out.append({"actividad": ln, "titulo": titulo_actividad(ln), "corta": linea_corta(ln, repetidos), "estado": estado})
    return out


_GENERICAS = {"total", "navideno", "navidena", "navidad", "diciembre", "noche", "noches", "programa", "horario",
              "horarios", "temporada", "evento", "eventos", "libro", "lanzamiento", "recital", "poetico", "centro",
              "comercial", "puente", "llenas", "estrellas"}


def evento_mencionado(evs: list, texto: str):
    pal = set(palabras(texto))
    mejor, puntaje = None, 0.0
    for e in evs:
        claves = [p for p in palabras(e.name) if len(p) >= 3 and p not in {"del", "las", "los", "una"}]
        if not claves:
            continue
        p = sum(1 for c in claves if c in pal) / len(claves)
        if p > puntaje:
            mejor, puntaje = e, p
    if puntaje >= 0.5:
        return mejor
    # 01/12: «¿a qué hora son las novenas?» → la actividad está dentro de la programación del mes
    from datetime import date
    for e in evs:
        for a in actividades(e, date.today()) or []:
            claves = [p for p in palabras(a["titulo"]) if len(p) >= 4 and p not in {"para", "todo", "todos", "desde"}]
            if any(c in pal and c not in _GENERICAS for c in claves):
                return e
    return None


def ficha_para_lista(e, hoy) -> dict:
    """01/12 («parece una chorrera de texto»): en la lista general cada evento va corto. Sin la descripción larga
    (tarifas, invitados…) y los programas con su línea corta por actividad."""
    d = ficha_evento(e, hoy)
    desc = re.split(r"(?<=[.!?])\s", d.get("descripcion") or "", 1)[0]
    d["descripcion"] = desc[:140]
    if d.get("programa_corto") and not es_programacion_del_mall(e):
        # 05/12: en la lista general la Casa del Libro salía con sus 12 actividades (larguísimo). Aquí va la
        # cuenta y la próxima; el programa completo, cuando lo pidan.
        faltan = d.pop("programa_corto")
        d.pop("actividades_que_faltan", None)
        d.pop("actividades_que_ya_pasaron", None)
        d["cuantas_actividades_faltan"] = len(faltan)
        d["proxima_actividad"] = faltan[0] if faltan else None
        d["programa_completo"] = "se da solo si lo piden (ofrécelo en una frase)"
    elif d.get("programa_corto"):
        d["actividades_que_faltan"] = d.pop("programa_corto")
        n = len(d.pop("actividades_que_ya_pasaron", []) or [])
        if n:
            d["actividades_que_ya_pasaron"] = n
    return d


def ficha_evento(e, hoy) -> dict:
    d = {"nombre": e.name, "fecha": e.date, "hora": e.time, "lugar": e.location, "descripcion": e.description}
    acts = actividades(e, hoy)
    if acts:
        # 01/12: el programa va calculado por el código (cuáles son hoy, cuáles faltan, cuáles ya pasaron)
        d["descripcion"] = "\n".join(l for l in (e.description or "").split("\n") if not _LINEA_ACT.match(l)).strip()
        d["actividades_que_faltan"] = [("HOY · " if a["estado"] == "hoy" else "") + a["actividad"]
                                       for a in acts if a["estado"] != "ya pasó"]
        d["programa_corto"] = [("HOY · " if a["estado"] == "hoy" else "") + a["corta"]
                               for a in acts if a["estado"] != "ya pasó"]
        pasadas = [a["actividad"] for a in acts if a["estado"] == "ya pasó"]
        if pasadas:
            d["actividades_que_ya_pasaron"] = pasadas
    faltan = dias_para(e.date, hoy)
    if faltan is not None:
        d["dias_para_el_evento"] = faltan
    # el código decide si cae hoy o este fin de semana (el modelo se equivocaba contando días)
    from datetime import timedelta
    sab = hoy + timedelta(days=(5 - hoy.weekday()) % 7) if hoy.weekday() != 6 else hoy - timedelta(days=1)
    dias = _dias_del_evento(e.date, hoy, e.time, e.description)
    if dias is not None:
        d["es_hoy"] = hoy in dias
        futuros = sorted(x for x in dias if x >= hoy)
        if futuros and len(dias) > 1 and futuros[0] != min(dias):
            nombre_dia = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][futuros[0].weekday()]
            d["proxima_vez"] = "hoy" if futuros[0] == hoy else f"{nombre_dia} {futuros[0].strftime('%d/%m/%Y')}"
        d["es_este_fin_de_semana"] = bool({sab, sab + timedelta(days=1)} & dias)
        d["es_en_los_proximos_7_dias"] = any(hoy + timedelta(days=i) in dias for i in range(7))
    else:   # recurrentes: "todos los domingos" (en la fecha o, si la fecha está vacía, en la descripción)
        import re
        from ..conocimiento.vigencia import recurrencia
        rec = recurrencia(e.date, e.description)
        if rec and not e.date:
            d["fecha"] = rec[0][0].upper() + rec[0][1:]
        if rec:      # el modelo calculaba mal el día ("domingo 29/10" cuando era 01/11)
            from datetime import timedelta
            prox = next(hoy + timedelta(days=i) for i in range(8) if (hoy + timedelta(days=i)).weekday() in rec[1])
            dia = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][prox.weekday()]
            d["proxima_vez"] = "hoy" if prox == hoy else f"{dia} {prox.strftime('%d/%m/%Y')}"
            d["es_en_los_proximos_7_dias"] = True
        f = (e.date or (rec[0] if rec else "")).lower()
        nombres = ["lunes", "martes", "miercoles", "miércoles", "jueves", "viernes", "sabado", "sábado", "domingo"]
        dia_hoy = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][hoy.weekday()]
        if any(n in f for n in nombres):
            d["es_hoy"] = dia_hoy in f or (dia_hoy == "miércoles" and "miercoles" in f) or (dia_hoy == "sábado" and "sabado" in f)
            d["es_este_fin_de_semana"] = bool(re.search(r"s[aá]bado|domingo|fin de semana", f))
    return {k: v for k, v in d.items() if v not in (None, "")}


def _dias_del_evento(fecha_texto, hoy, *textos_recurrencia):
    """Días en que ocurre el evento (rango 'del 23/10 al 25/10' o una fecha); None si es recurrente o no se entiende.
    01/12: un rango con «todos los sábados» (Cine 5 Estrellas Navideño, 05/12 al 26/12) son solo esos sábados, no
    todos los días del rango (si no, «¿qué hay hoy?» un martes decía que había cine)."""
    from datetime import timedelta
    from ..conocimiento.vigencia import fecha_inicio, fecha_final as fecha_fin
    try:
        ini, fin = fecha_inicio(fecha_texto), fecha_fin(fecha_texto)
    except Exception:
        return None
    if not ini:
        return None
    fin = fin or ini
    if (fin - ini).days > 60:
        return None
    dias = {ini + timedelta(days=i) for i in range((fin - ini).days + 1)}
    if textos_recurrencia and fin > ini:
        from ..conocimiento.vigencia import recurrencia
        rec = recurrencia(*textos_recurrencia)
        if rec:
            dias = {d for d in dias if d.weekday() in rec[1]} or dias
    return dias


FORMATO_LISTA = (
    "FORMATO (WhatsApp, que dé gusto leer): una frase corta de saludo; luego bloques con un título en negrita y un "
    "emoji (p. ej. 🎄 *Programación de diciembre*, 📚 *Casa del Libro*, 🎉 *Otros eventos*), separados por una línea "
    "en blanco; cada evento o actividad en UNA línea corta (máx. ~65 caracteres): «• *día/fecha · hora* — nombre · "
    "lugar». SIN descripciones, sin tarifas, sin «Invita», sin repetir el lugar si es el mismo de todo el bloque, sin "
    "frases como «es hoy y está en los próximos 7 días». Al final UNA pregunta corta. Nada de párrafos.")


_PIDE_ACTIVIDADES = re.compile(r"\b(actividad\w*|programa\w*|evento\w*|agenda|talleres?|cronograma|que hay|"
                               r"que van a hacer|planes?)\b")


def sumar_eventos_del_local(ctx, nombre_local: str, datos: Datos) -> None:
    """A la ficha de un local le suma sus eventos vigentes (15/11: «¿qué actividades hay en la Casa del Libro?»
    respondía la descripción genérica y no el programa de noviembre que estaba cargado como evento).
    Si preguntan por actividades o programación, va el programa COMPLETO y el afiche del evento."""
    try:
        hoy = ctx.ahora.date()
        nombre = normalizar(nombre_local or "")
        if len(nombre) < 5:
            return
        evs = [e for e in eventos_vigentes(ctx.db, hoy)
               if re.search(rf"\b{re.escape(nombre)}\b", normalizar(f"{e.name} {e.location}"))]
        if not evs:
            return
        datos.hechos["eventos_y_actividades_de_este_local"] = [ficha_evento(e, hoy) for e in evs]
        if _PIDE_ACTIVIDADES.search(normalizar(ctx.mensaje)):
            datos.hechos["como_responder"] = (
                "El cliente pregunta por las actividades o la programación de este local: responde con el programa de "
                f"«eventos_y_actividades_de_este_local», una línea por actividad con su día, hora y nombre, sin "
                f"resumir ni omitir ninguna de las que FALTAN (hoy es {hoy:%d/%m/%Y}); las que ya pasaron no se "
                "listan, se dicen en una frase. Con el link del grupo si viene. De la ficha del local da solo la "
                "ubicación y el contacto en una línea. No describas las fotos.")
            foto = foto_principal(ctx.db, "event", evs[0].id, respaldo=evs[0].photo_url)
            if foto:
                datos.adjuntos = [a for a in datos.adjuntos if a.tipo != "imagen"]
                datos.adjuntos.append(Adjunto(tipo="imagen", url=foto, leyenda=evs[0].name))
        else:
            datos.hechos["como_usar_eventos"] = "Este local tiene un evento vigente: menciónalo en UNA línea al final."
    except Exception as e:
        if hasattr(ctx, "traza"):
            ctx.traza.alerta(f"eventos del local: {e}")
        try:
            ctx.db.rollback()
        except Exception:
            pass


MAX_AFICHES = 1     # 11/11 (pedido del centro comercial): en la lista general va UN afiche de referencia, no uno por evento


def _quitar_promesa_de_afiches(ctx, texto: str, imagenes: int) -> str:
    """«Los afiches de ambos eventos van adjuntos» con un solo afiche, «¿quieres que te envíe el afiche?» cuando
    ya se envió, o «te dejo el afiche» sin ninguno: se quita esa frase. El cliente ve las imágenes que llegan."""
    import re
    if not texto:
        return texto
    patrones = [r"\bte (?:env|mand|pas|dej|comparto)\w*[^.?!\n]*\bafiche", r"\b(?:quieres|deseas|gustaria)\b[^.?!\n]*\bafiche"]
    if imagenes < 2:
        patrones += [r"\bafiches\b", r"\b(?:ambos|los dos)\b[^.?!\n]*\bafiche"]
    if imagenes == 0:
        patrones += [r"\bafiche\b", r"\bimagen(?:es)?\b"]
    malo = re.compile("(?i)" + "|".join(patrones))
    if not malo.search(texto):
        return texto
    if hasattr(ctx, "traza"):
        ctx.traza.alerta("frase sobre afiches que no corresponde: se quitó")
    out = []
    for linea in texto.split("\n"):        # se conservan los saltos de línea originales
        frases = re.split(r"(?<=[.!?])\s+", linea)
        buenas = [f for f in frases if not malo.search(f)]
        if len(buenas) < len(frases):
            buenas = [f for f in buenas if re.search(r"[^\W_]", f)]   # sin un «🎉» suelto
        if not buenas and linea.strip():
            continue
        out.append(" ".join(buenas))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


class Eventos(Flujo):
    nombre = "eventos"
    descripcion = "eventos y actividades del centro comercial (concursos, carreras, ferias, misa) e inscripciones"
    temperatura = 0.5
    max_tokens = 1200       # un programa de 11 actividades (Casa del Libro) no cabía en 600

    def componer(self, ctx, datos, texto):
        """Lista general: adjunta UN afiche de referencia (el del primer evento que nombra la respuesta).
        Si preguntan por un evento concreto, va el afiche de ese evento (eso lo hace reunir)."""
        from ..conocimiento.texto import normalizar
        afiches = datos.meta.get("afiches") or {}
        if afiches and texto:
            t = normalizar(texto)
            ya = {a.url for a in datos.adjuntos}
            def nucleo(n):   # "Run Run Kids 2026" también vale escrito "Run Run Kids"
                import re
                return re.sub(r"\s*\b\d{4}\b\s*$", "", normalizar(n)).strip()
            # 27/11: de los que nombra la respuesta, va el afiche del MÁS ACTUAL (el que es hoy o el más próximo)
            cerca = datos.meta.get("cercania") or {}
            nombrados = sorted((cerca.get(n, 99), t.find(nucleo(n)), n) for n in afiches if nucleo(n) and nucleo(n) in t)
            for *_, n in nombrados[:MAX_AFICHES]:
                if afiches[n] not in ya:
                    datos.adjuntos.append(Adjunto(tipo="imagen", url=afiches[n], leyenda=n))
        return _quitar_promesa_de_afiches(ctx, texto, sum(1 for a in datos.adjuntos if a.tipo == "imagen"))

    async def reunir(self, ctx: Contexto) -> Datos:
        db, hoy = ctx.db, ctx.ahora.date()
        d = ctx.decision
        texto = f"{ctx.mensaje} {(d.consulta if d else '')} {(d.entidades.get('evento') if d else '') or ''}"
        todos = eventos_vigentes(db, hoy)
        programador = programador_del_mes(db, todos)
        evs = todos
        e = evento_mencionado(evs, texto)
        recordado = ctx.estado.ultimas_entidades.get("evento")
        if not e and recordado and d and d.es_seguimiento:
            e = next((x for x in evs if x.name == recordado), None)
        hechos = {"hoy": hoy.strftime("%d/%m/%Y"),
                  "inscripciones_solo_si_el_evento_requiere_inscripcion_y_la_descripcion_no_dice_como":
                      "línea del centro comercial 317 432 0138 · https://wa.me/573174320138"}
        datos = Datos(hechos=hechos, meta={"sin_promo": True})
        if e:
            hechos["evento"] = ficha_evento(e, hoy)
            datos.entidades["evento"] = e.name
            if hechos["evento"].get("actividades_que_faltan") is not None:
                hechos["como_responder"] = (
                    "Este evento es un PROGRAMA con varias actividades (ya calculadas: las que dicen HOY son hoy). Si el "
                    "cliente pregunta por UNA actividad (las novenas, el cine, Cheers Runners…), responde esa con su "
                    "día, hora y lugar EXACTOS y sus detalles de «actividades_que_faltan». Si pregunta por el programa o "
                    "qué hay, copia «programa_corto»: TODAS las que faltan, una línea corta cada una (el día y la hora "
                    "en negrita), sin descripciones ni «Invita», sin omitir ninguna ni cambiar horas. Las que ya pasaron "
                    "no se listan. La imagen del programa va adjunta: no la describas.\n" + FORMATO_LISTA)
            foto = foto_principal(db, "event", e.id, respaldo=e.photo_url)
            if foto:
                datos.adjuntos.append(Adjunto(tipo="imagen", url=foto, leyenda=e.name))
        else:
            prog_ev = next((x for x in evs if es_programacion_del_mall(x) and actividades(x, hoy)), None)
            if prog_ev:     # «La Santa Misa» está en la programación y como evento aparte: en la lista, una sola vez
                titulos = {normalizar(a["titulo"]) for a in actividades(prog_ev, hoy)}
                evs = [x for x in evs if x is prog_ev or normalizar(x.name) not in titulos]
            hechos["eventos_vigentes"] = ([ficha_para_lista(x, hoy) for x in evs]
                                          or "no hay eventos programados por ahora")
            prog = prog_ev.name if prog_ev else None
            otros = [x.name for x in evs if actividades(x, hoy) and not es_programacion_del_mall(x)]
            if prog or otros:
                hechos["programas"] = (
                    (f"«{prog}» es la programación del mes del centro comercial: van TODAS sus «actividades_que_faltan», "
                     "una línea corta cada una, con el día y la hora tal cual. " if prog else "") +
                    (f"{', '.join('«' + o + '»' for o in otros)}: en la lista general va en UNA sola línea (fechas, "
                     "lugar y cuántas actividades faltan) y ofreces el programa completo. " if otros else ""))
            # Afiches: se envían solo los de los eventos que la respuesta termine nombrando (ver componer)
            afiches = {}
            for x in evs:
                f = foto_principal(db, "event", x.id, respaldo=x.photo_url)
                if f:
                    afiches[x.name] = f
            datos.meta["afiches"] = afiches
            if programador:
                # 01/12: la imagen de la lista general es el programador completo del mes (ahí se ve todo)
                datos.meta["afiches"] = {}
                datos.adjuntos.append(Adjunto(tipo="imagen", url=programador[0], leyenda=programador[1]))
                hechos["imagen"] = ("va adjunta UNA imagen: el programador completo del mes del centro comercial. No la "
                                    "describas ni hables de afiches; nombra en el texto todos los eventos.")
            hechos["formato"] = FORMATO_LISTA
            from .la_mas_actual import _cercania_evento
            datos.meta["cercania"] = {x.name: _cercania_evento(x, hoy) for x in evs}
            if afiches and not programador:
                # Antes decía «los afiches se envían aparte» y el modelo prometía «los afiches de ambos eventos»
                # aunque solo uno tuviera afiche. Ahora sabe cuáles tienen, y no debe hablar de afiches.
                hechos["eventos_con_afiche"] = sorted(afiches)
                hechos["afiches"] = ("el sistema adjunta UN solo afiche de referencia (el del primer evento que "
                                     "nombres); no escribas nada sobre afiches ni imágenes en la respuesta")
            nombre = d.entidades.get("evento") if d else None
            if nombre and programador and normalizar(nombre) == normalizar(programador[1]):
                nombre = None       # pidió «la programación de diciembre»: es esta lista con el programador
            if nombre:
                hechos["evento_pedido_no_encontrado"] = nombre
        return datos