"""
Any 3.0: el mismo orden de Any 2.0, pero la parte que fallaba (entender la pregunta y encontrar los datos) la
hace un agente que lee TODO, y una segunda IA vigila cada respuesta antes de enviarla.

    contexto → (casos especiales → Any 2.0 tal cual)
             → CEREBRO: elige del directorio completo qué responde la pregunta (IDs que el código valida)
             → DATOS: el código arma los datos verificados de esos IDs (las mismas fichas y listas de Any 2.0)
             → REDACTOR: escribe con los prompts de Any 2.0 (ya pulidos), solo con esos datos
             → VIGILANTE: revisa la respuesta contra los datos → quita locales que no son / reescribe una vez /
               usa la respuesta armada por código
             → guardias de salida de Any 2.0 → guardar → traza

Lo que Any 3.0 no maneja distinto (fotos que manda el cliente, un domicilio a medias, cine, quejas y
emergencias, administración, bot en pausa, privacidad) lo responde Any 2.0 exactamente igual que hoy.
Si algo de Any 3.0 falla, también responde Any 2.0: el cliente nunca se queda sin respuesta.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime

from any.config import ZONA_HORARIA
from any.conocimiento.texto import normalizar
from any.flujos import FLUJOS
from any.flujos.base import Datos
from any.flujos.eventos import sumar_eventos_del_local
from any.flujos.sorteos_promos import enfocar as enfocar_promos, sumar_promos_del_local
from any.conocimiento.personas import locales_por_persona
from any.flujos.novedades import es_pregunta_general, es_pregunta_general_fuerte, reunir as reunir_novedades
from any.llm import ErrorLLM
from any.nucleo import estado as est
from any.nucleo import guardias, mensajes, promociones
from any.nucleo.harness import _cargar_modelos
from any.nucleo.harness import procesar as procesar_any2
from any.nucleo.tipos import Contexto, Decision, Respuesta
from any.nucleo.trazas import Traza

from . import cerebro, llm, vigilante
from .directorio import construir

log = logging.getLogger("any3")

# Temas que Any 2.0 ya maneja bien con su propia lógica (estado, acciones, cartelera): se le pasan tal cual
DELEGADOS = {"cine", "domicilios", "emergencia_queja", "administracion"}
FLUJO_DE = {"locales": "locales", "no_hay": "locales", "info": "servicios_mall", "eventos": "eventos",
            "sorteos_promos": "sorteos_promos", "conversacion": "conversacion", "aclarar": "conversacion"}
_PIDE = {"general": None, "precios": "carta", "telefono": "telefono", "ubicacion": "ubicacion", "horario": "horario",
         "carta": "carta", "instagram": "instagram", "foto": "foto"}
LINEA_MALL = "317 432 0138"


# Contadores desde que arrancó el servidor (se ven en /any3/estado): cuántos respondió Any 3.0, cuántos pasó a
# Any 2.0 por tema (normal) y cuántos por ERROR (lo que hay que vigilar al ponerla de principal).
import collections as _col
CONTADOR: _col.Counter = _col.Counter()
SEGUNDOS: _col.deque = _col.deque(maxlen=300)
_ERRORES_A_ANY2 = ("cerebro falló", "error")      # «tema de Any 2.0: …» es normal (cine, domicilios, QR…)


async def _any2(db, telefono, nombre, mensaje, ahora, modo, imagen, es_audio, motivo: str) -> Respuesta:
    if modo == "produccion":
        es_error = motivo.startswith(_ERRORES_A_ANY2)
        CONTADOR["pasó a Any 2.0 por error" if es_error else "pasó a Any 2.0 (tema de Any 2.0)"] += 1
        if es_error:
            try:
                from services.bandeja import registrar_problema
                registrar_problema("Any 3.0 falló y respondió Any 2.0", telefono, motivo)
            except Exception:
                pass
    from any.nucleo.trazas import MOTIVO_ANY3
    marca = MOTIVO_ANY3.set(motivo)
    try:
        r = await procesar_any2(db, telefono, nombre, mensaje, ahora=ahora, modo=modo, imagen=imagen, es_audio=es_audio)
    finally:
        MOTIVO_ANY3.reset(marca)
    r.meta["any3"] = {"respondio": "any2", "motivo": motivo}
    return r

def _es_consulta_cantidad_total_locales(mensaje: str) -> bool:
    """Identifica preguntas por el total general de locales del centro comercial."""

    t = normalizar(mensaje)

    # No confundir el conteo general con búsquedas de locales que venden productos.
    if re.search(
        r"\b(venden|vende|vendan|ofrecen|ofrece|ofrezcan|"
        r"comercializan|comercializa|manejan|maneja)\b",
        t,
    ):
        return False

    patrones = (
        r"\bcuantos?\s+locales?\s+(?:tiene|hay|existen)\s+"
        r"(?:el\s+)?(?:cc|centro comercial|mall|puente)\b",

        r"\bcuantos?\s+locales?\s+hay\s+en\s+"
        r"(?:el\s+)?(?:cc|centro comercial|mall|puente)\b",

        r"\b(?:cantidad|total|numero)\s+de\s+locales?\s+"
        r"(?:del|de el|en el)\s+(?:cc|centro comercial|mall|puente)\b",
    )

    return any(re.search(patron, t) for patron in patrones)

async def procesar(db, telefono: str, nombre: str, mensaje: str, ahora: datetime | None = None,
                   modo: str = "prueba", imagen: bytes | None = None, es_audio: bool = False) -> Respuesta:
    ahora = ahora or datetime.now(ZONA_HORARIA)
    if ahora.tzinfo is None:
        ahora = ahora.replace(tzinfo=ZONA_HORARIA)
    mensaje = (mensaje or "").strip()
    args = (db, telefono, nombre, mensaje, ahora, modo, imagen, es_audio)
    try:
        _cargar_modelos()
        est.asegurar_tablas(db)
        if imagen or not mensaje:
            return await _any2(*args, motivo="foto o mensaje vacío")
        estado = est.cargar_estado(db, telefono, ahora)
        if estado.flujo_activo:                      # un domicilio a medias: lo termina Any 2.0
            return await _any2(*args, motivo=f"flujo activo: {estado.flujo_activo}")
        if guardias.bot_en_pausa(db, telefono, ahora):
            return await _any2(*args, motivo="bot en pausa (asesor humano)")
        historial, sesion_nueva = est.cargar_historial(db, telefono, ahora)
        traza = Traza(telefono, mensaje, modo)
        t0 = time.monotonic()
        ctx = Contexto(db=db, telefono=telefono, nombre=nombre, mensaje=mensaje, ahora=ahora, historial=historial,
                       sesion_nueva=sesion_nueva, estado=estado, traza=traza, modo=modo)
        ctx._any3_t0 = t0
        if guardias.privacidad(ctx) is not None:      # pedir borrar datos, etc.: lo maneja Any 2.0
            return await _any2(*args, motivo="privacidad")
        regla = _regla_fija_de_any2(db, mensaje)
        if regla:                                     # emergencia, QR de zona, «?», salón de eventos: reglas exactas
            return await _any2(*args, motivo=f"tema de Any 2.0: {regla}")
        traza.paso("contexto", {"motor": "any3", "turnos_historial": len(historial), "sesion_nueva": sesion_nueva,
                                "recordado": estado.ultimas_entidades})
    except Exception as e:
        log.exception("Any 3.0 falló preparando el contexto")
        try:
            db.rollback()
        except Exception:
            pass
        return await _any2(*args, motivo=f"error preparando: {e!r}"[:200])

    # ── Conteo general de locales / Cerebro ──
    conteo_locales = None

    try:
        directorio = construir(db, ahora.date())

        if _es_consulta_cantidad_total_locales(mensaje):
            # El directorio ya contiene los registros activos.
            registros = list(directorio.locales.values())

            # Excluir Torre Médica y servicios generales del centro comercial.
            comerciales = [
                local for local in registros
                if not local.es_torre and not local.es_servicio
            ]

            conteo_locales = {
                "total": len(comerciales),
                "registros_activos": len(registros),
                "torre_excluida": sum(1 for l in registros if l.es_torre),
                "servicios_excluidos": sum(1 for l in registros if l.es_servicio),
                "metodo": "conteo_directo_del_directorio",
            }

        else:
            # Las demás preguntas continúan usando el cerebro como antes.
            el = await cerebro.elegir(ctx, directorio)

    except Exception as e:
        log.warning("Any 3.0: el cerebro falló, responde Any 2.0: %r", e)
        try:
            db.rollback()
        except Exception:
            pass
        return await _any2(*args, motivo=f"cerebro falló: {e!r}"[:200])

    # ── Respuesta directa para el conteo general ──
    if conteo_locales is not None:
        total = conteo_locales["total"]

        ctx.decision = Decision(
            "locales",
            {"categoria": "cantidad de locales"},
            False,
            "¿Cuántos locales comerciales activos tiene el Centro Comercial El Puente?",
            "Conteo directo del directorio activo, excluyendo Torre Médica y servicios generales.",
            "regla",
        )

        traza.paso(
            "datos_reunidos",
            {
                "flujo": "locales",
                "metodo": "conteo_determinista",
                "hechos": conteo_locales,
            },
        )

        # Mantener el comportamiento habitual de promociones.
        try:
            ctx.promo = promociones.elegir(ctx, "locales")
            if ctx.promo:
                traza.paso("promocion_elegida", ctx.promo)
        except Exception as e:
            traza.alerta(f"regla de promociones falló: {e}")
            ctx.db.rollback()

        r = Respuesta(
            texto=(
                f"El directorio del Centro Comercial El Puente registra actualmente "
                f"{total} locales y actividades comerciales activos. "
                "El conteo no incluye las oficinas y consultorios de la Torre Médica "
                "ni los servicios generales del centro comercial. 😊"
            ),
            flujo="locales",
            entidades={"categoria": "cantidad de locales"},
            meta={
                "any3": {
                    "accion": "conteo_locales",
                    "cantidad": total,
                    "metodo": "directorio",
                }
            },
        )

        # Pasar por las mismas guardias, historial y trazas de salida.
        r = _salida(ctx, r, es_audio)

        if modo == "produccion":
            CONTADOR["respondió Any 3.0"] += 1
            SEGUNDOS.append(time.monotonic() - ctx._any3_t0)

        return r
    traza.paso("cerebro", {**el.dict(), "nombres": [directorio.nombre(i) for i in el.ids + el.info_ids]})
    if el.accion in DELEGADOS:
        return await _any2(*args, motivo=f"tema de Any 2.0: {el.accion}")

    try:
        r = await _responder(ctx, el, directorio)
    except Exception as e:
        log.exception("Any 3.0 falló respondiendo")
        try:
            db.rollback()
        except Exception:
            pass
        return await _any2(*args, motivo=f"error respondiendo: {e!r}"[:200])
    r = _salida(ctx, r, es_audio)
    if modo == "produccion":
        CONTADOR["respondió Any 3.0"] += 1
        SEGUNDOS.append(time.monotonic() - ctx._any3_t0)
    return r


def _regla_fija_de_any2(db, mensaje: str) -> str | None:
    """Las reglas exactas que Any 2.0 aplica ANTES de pensar (no dependen de la IA): se respetan igual.
    Así Any 3.0 hace todo lo que hace Any 2.0: una emergencia nunca pasa por el modelo, el QR de una zona se
    registra, un «?» suelto pide aclarar y el alquiler de salones va con los números de reservas."""
    from any.nucleo.router import regla_emergencia, regla_salon_eventos
    from any.flujos.navegacion_qr import codigo_qr
    if regla_emergencia(mensaje):
        return "emergencia"
    if codigo_qr(db, mensaje):
        return "QR de zona"
    if not re.search(r"[0-9A-Za-zÁÉÍÓÚáéíóúÑñÜü]", mensaje or ""):
        return "mensaje sin palabras"
    if regla_salon_eventos(mensaje):
        return "salón de eventos"
    return None


# ── Datos verificados a partir de lo que eligió el cerebro ─────────

def _datos(ctx, el, d) -> tuple[str, Datos | None]:
    """(nombre del flujo cuyo redactor se usa, datos). Datos None = se usan los del propio flujo de Any 2.0."""
    from any.flujos.locales import Locales
    from any.conocimiento.areas import ficha_area
    flujo = FLUJO_DE[el.accion]
    pide = _PIDE.get(el.pide)
    locs = [d.locales[i] for i in el.ids]
    info = []
    for k in el.info_ids:
        f = d.info[k]
        info.append(ficha_area(f["area"]) if f.get("fuente") == "areas" else
                    {"titulo": f["titulo"], "contenido": f["contenido"]})

    if el.accion == "locales":
        if len(locs) == 1:
            datos = Locales()._ficha(locs[0], pide)
            sumar_eventos_del_local(ctx, locs[0].nombre, datos)
            sumar_promos_del_local(ctx, locs[0].nombre, datos)
            if not el.es_local_concreto:
                # 15/12: decía «Es el ÚNICO local…» y Any respondía «el único restaurante que tiene perros
                # calientes es HAMBURGO» (Mero Merito también vende). Nunca se afirma exclusividad.
                datos.hechos["nota"] = (f"Este local tiene lo que busca («{el.busqueda or ctx.mensaje}»): da sus datos. "
                                        "NO digas que es el único ni «solo aquí» (puede haber otros que también lo "
                                        "tengan).")
            if el.tambien_producto:
                datos.hechos["tambien_puede_ser_producto"] = (
                    f"«{ctx.mensaje}» es el nombre de esta tienda, pero también puede ser el producto "
                    f"«{el.tambien_producto}». Da la ficha de la tienda y cierra con UNA línea preguntando si más bien "
                    f"busca dónde venden {el.tambien_producto}.")
        else:
            if pide == "carta":     # «¿qué restaurantes tienen carta?»: solo los que la tienen (como Any 2.0)
                from any.flujos.locales import carta_de
                con_carta = [l for l in locs if any(carta_de(l))]
                if con_carta:
                    locs = con_carta
                else:
                    pide = None
            datos = Locales()._datos_lista(locs, el.busqueda or el.consulta or ctx.mensaje, pide)
            if pide in ("telefono", "instagram"):
                datos.hechos["nota"] = "Los contactos de cada local van en la lista que pone el sistema."
        if pide == "horario" or re.search(r"horario|abiert|abren|cierran|a esta hora", normalizar(ctx.mensaje)):
            from any.conocimiento.servicios import info_mall
            hg = info_mall(ctx.db).get("horario_general")
            if hg:
                datos.hechos["horario_general_del_centro_comercial"] = hg
        if info:
            datos.hechos["info_oficial_relacionada"] = info
        if re.search(r"\bal lado\b|\bjunto a\b|\bvecin\w*|\bdiagonal\b|\bpegad[oa]\b|\bcontiguo\b", normalizar(ctx.mensaje)):
            # 05/12: «¿Al lado de qué local?» → «está justo al lado de…» con vecinos deducidos por el número
            datos.hechos["certeza"] = (
                "Los vecinos se deducen por el NÚMERO de local (no hay un plano): dilo así, «por la numeración, cerca "
                "están…», sin «justo al lado», y si no lo ubica, que pregunte en el Punto de Información.")
        elif el.certeza == "probable":
            datos.hechos["certeza"] = ("Estos locales PROBABLEMENTE lo tienen (no lo declaran exactamente): dilo así, "
                                       "«puedes encontrarlo en…», y sugiere confirmar por WhatsApp antes de ir.")
        if el.tambien:
            datos.hechos["tambien_podrias_preguntar_en"] = (
                "El sistema agrega al final una línea con otros locales que podrían tenerlo pero no lo tienen "
                "registrado; tú no los nombres.")
        datos.entidades["any3_ids"] = el.ids[:20]
        return flujo, datos

    if el.accion == "no_hay":
        # 27/11 (administración del centro comercial): «no lo tengo registrado» suena a «la administración no cargó
        # ese dato». Se responde según QUÉ no se encontró (ver no_encontrado.py).
        from any.conocimiento.no_encontrado import como_responder_no_hay
        tipo, como, extra = como_responder_no_hay(ctx, el)
        hechos = {"modo": "info_relacionada" if info else "sin_resultados", "busqueda": el.busqueda or ctx.mensaje,
                  "que_no_se_encontro": tipo, "linea_del_centro_comercial": LINEA_MALL, "como_responder": como, **extra}
        if info:
            hechos["info_oficial_relacionada"] = info
        return flujo, Datos(hechos=hechos, entidades={"categoria": el.busqueda} if el.busqueda else {})

    if el.accion == "info":
        return flujo, None        # se usan los datos de Any 2.0 + lo que eligió el cerebro (ver _responder)
    return flujo, None


async def _datos_de_flujo(ctx, el, d, flujo_obj) -> Datos:
    """Temas cuyo flujo de Any 2.0 arma bien sus datos (eventos, sorteos, conversación, servicios): se usan, y se
    les suma lo que eligió el cerebro."""
    from any.conocimiento.areas import ficha_area
    datos = await flujo_obj.reunir(ctx)
    if el.accion == "sorteos_promos" and (el.ids_promos or el.ids):
        # 26/11: «¿qué promociones tiene Jumbo?» → solo las de Jumbo, cada una con su imagen
        enfocar_promos(ctx, datos, [d.promos[i] for i in el.ids_promos if i in d.promos],
                       [d.sorteos[i] for i in el.ids_promos if i in d.sorteos],
                       [d.locales[i].id for i in el.ids if i in d.locales])
    if el.accion == "info":
        elegidos = []
        for k in el.info_ids:
            f = d.info[k]
            elegidos.append(ficha_area(f["area"]) if f.get("fuente") == "areas" else
                            {"titulo": f["titulo"], "contenido": f["contenido"]})
        # 21/12: las fotos salen de la entrada que eligió el cerebro (ej. «Cajeros automáticos»), no de otra
        from any.conocimiento.buscador import Fragmento
        from any.flujos.servicios_mall import fotos_de_conocimiento, poner_fotos
        frs = [Fragmento(d.info[k]["titulo"], "", "conocimiento", id=d.info[k]["kid"])
               for k in el.info_ids if d.info.get(k, {}).get("kid")]
        poner_fotos(datos, fotos_de_conocimiento(ctx.db, frs, ctx.mensaje) if frs else [])
        previos = datos.hechos.get("fragmentos_relevantes") or []
        titulos = {normalizar(str(x.get("titulo") or x.get("area") or "")) for x in elegidos}
        datos.hechos["fragmentos_relevantes"] = elegidos + [p for p in previos
                                                             if normalizar(str(p.get("titulo") or "")) not in titulos][:3]
        if el.ids:
            locs = [d.locales[i] for i in el.ids][:8]
            datos.hechos["locales_relacionados"] = [l.ficha() for l in locs]
            datos.hechos["como_usar_locales_relacionados"] = (
                "Si la información oficial no dice dónde queda o cómo se accede a lo que piden, y uno de estos locales lo "
                "ofrece, dalo como opción concreta con su ubicación (zona, o piso y oficina si es de la Torre) y su "
                "contacto. No respondas solo «no tengo el dato» cuando aquí hay algo útil.")
            datos.meta.setdefault("telefonos_validos", []).extend(l.telefono for l in locs if l.telefono)
            datos.entidades["any3_ids"] = el.ids[:20]
    return datos


# ── Redactar, vigilar, corregir ───────────────────────────────────

_ESTILO = ("Formato: las horas SIEMPRE como vienen en los datos, en formato de 12 horas con a. m./p. m. (nunca «19:00»). "
           "Emojis pocos y con sentido (😊 🙌 🎄 📍), nunca sueltos dentro de una frase ni en lugar de palabras. "
           "Si el sistema pone una lista ({LISTA}), tú NO escribes nombres, enlaces ni contactos de locales. "
           "El nombre de un local se escribe EXACTO como viene en los datos: la tienda *Tennis* (marca de ropa) va con "
           "doble n y no es lo mismo que «tenis» (los zapatos); si hablas de esa tienda, aclara que es la marca Tennis.")


async def _redactar(flujo_obj, ctx, datos: Datos, correccion: str = "") -> tuple[str, str]:
    """(texto crudo del modelo, texto compuesto). Mismos mensajes que Any 2.0 (persona + instrucciones del flujo +
    datos verificados + historial) con el modelo de Any 3.0."""
    msgs = flujo_obj._mensajes(ctx, datos)
    msgs.insert(-1, {"role": "system", "content": _ESTILO})
    if correccion:
        msgs.insert(-1, {"role": "system", "content": (
            "REVISIÓN DE CALIDAD: tu respuesta anterior fue RECHAZADA por esto: " + correccion +
            "\nEscríbela de nuevo corrigiendo eso. Usa SOLO los datos verificados; si un dato no está, no lo pongas.")})
    try:
        r = await asyncio.wait_for(llm.completar(msgs, temperatura=min(flujo_obj.temperatura, 0.4),
                                                 max_tokens=max(flujo_obj.max_tokens, 1200), razonamiento="low",
                                                 timeout_s=20), timeout=30)
        ctx.traza.llm(f"redactor_{flujo_obj.nombre}" + ("_correccion" if correccion else ""), r)
        crudo = r.texto or ""
    except (ErrorLLM, asyncio.TimeoutError) as e:
        ctx.traza.alerta(f"el redactor falló: {e}")
        crudo = ""
    if not crudo.strip():
        datos.meta["respaldo"] = True
        return "", flujo_obj.componer(ctx, datos, flujo_obj.respaldo(ctx, datos) or "")
    return crudo, flujo_obj.componer(ctx, datos, crudo)


def _para_vigilar(ctx, datos: Datos) -> dict:
    h = dict(datos.hechos)
    if datos.meta.get("lista"):
        h["lista_que_puso_el_sistema"] = datos.meta["lista"]
    if datos.adjuntos:
        h["se_adjunta"] = [a.dict() for a in datos.adjuntos]
    if ctx.promo:
        h["novedad_de_pasada"] = ctx.promo["datos"]
    return h


def _quitar_de_lista(ctx, datos: Datos, quitar: list[str], busqueda: str) -> Datos | None:
    """El vigilante dijo que estos locales no corresponden: se rearma la lista sin ellos (máximo la mitad)."""
    from any.conocimiento.catalogo import locales
    from any.flujos.locales import Locales
    nombres = datos.meta.get("lista_equidad") or []
    fuera = {normalizar(q) for q in quitar}
    quedan = [n for n in nombres if normalizar(n) not in fuera]
    if not nombres or len(quedan) == len(nombres) or len(quedan) < len(nombres) / 2 or not quedan:
        return None
    por_nombre = {l.nombre: l for l in locales(ctx.db)}
    sel = [por_nombre[n] for n in quedan if n in por_nombre]
    nuevo = Locales()._datos_lista(sel, busqueda, datos.hechos.get("lo_que_pide"))
    for k in ("horario_general_del_centro_comercial", "info_oficial_relacionada", "certeza", "nota", "filtro"):
        if k in datos.hechos:
            nuevo.hechos[k] = datos.hechos[k]
    nuevo.entidades = {**datos.entidades, **nuevo.entidades}
    nuevo.entidades["any3_ids"] = [f"L{l.id}" for l in sel]
    return nuevo


async def _responder(ctx, el, d) -> Respuesta:
    # 27/11: «Quiero una cita con la dra. Juliana Pinto» → «no está registrada» (está en la descripción de Mediwork,
    # que el directorio corta). Un profesional por su nombre se busca por código en las descripciones.
    persona = locales_por_persona(ctx.mensaje, d.locales.values())
    if persona and el.accion in ("no_hay", "aclarar", "info", "conversacion", "locales") \
            and not ({f"L{l.id}" for l in persona} & set(el.ids)):
        el.accion, el.aclaracion = "locales", ""
        el.ids = [f"L{l.id}" for l in persona][:3]
        el.es_local_concreto = len(el.ids) == 1
        ctx.traza.alerta(f"profesional por nombre: atiende en {', '.join(l.nombre for l in persona[:3])}")
    if ((el.accion in ("aclarar", "conversacion", "info") and es_pregunta_general(ctx.mensaje))
            or (el.accion in ("locales", "no_hay") and es_pregunta_general_fuerte(ctx.mensaje))):
        # 27/11: al repetir «¿qué hay este mes en el mall?» el cerebro pidió aclarar dos veces, aun cuando el
        # cliente dijo «todo lo que hay: eventos, sorteos o promociones». Eso se responde con todo junto.
        el.accion, el.aclaracion = "eventos", ""
        el.ids_eventos, el.ids_promos, el.ids = [], [], []
        # (y al repetirla eligió «locales» con Ibiza Social Club como «el local nuevo del mes»)
        ctx.traza.alerta("pregunta general (qué hay en el centro comercial): eventos, sorteos y promociones juntos")
    if el.accion == "aclarar":
        # 12/11: «¿Podrías especificar a qué te refieres con 'Polito'?» salía seco, sin la voz de Any.
        ctx.decision = Decision("conversacion", {}, False, el.consulta, el.razon, "any3")
        datos = Datos(hechos={"debes_preguntar": el.aclaracion,
                              "como": "Haz esa pregunta corta, con calidez y en tu tono (saluda si es el primer mensaje). "
                                      "No afirmes nada ni nombres locales."}, meta={"sin_promo": True})
        ctx.traza.paso("datos_reunidos", {"flujo": "conversacion", "hechos": datos.hechos})
        crudo, texto = await _redactar(FLUJOS["conversacion"], ctx, datos)
        if not crudo.strip():
            saludo = "¡Hola! Soy Any, la asistente del Centro Comercial El Puente 😊\n\n" if ctx.sesion_nueva else ""
            texto = saludo + el.aclaracion
        return Respuesta(texto, "conversacion", meta={"any3": {"accion": "aclarar"}})

    nombre_flujo, datos = _datos(ctx, el, d)
    general = (el.accion in ("eventos", "sorteos_promos") and not (el.ids_eventos or el.ids_promos or el.ids)
               and es_pregunta_general(ctx.mensaje))
    if general:             # 27/11: «¿qué hay este mes en el mall?» → eventos, sorteos y promociones, una sola foto
        nombre_flujo, datos = "eventos", None
    flujo_obj = FLUJOS[nombre_flujo]
    entidades = {}
    if el.accion == "locales" and len(el.ids) == 1:
        entidades["local"] = d.locales[el.ids[0]].nombre
    elif el.accion in ("locales", "no_hay") and el.busqueda:
        entidades["categoria"] = el.busqueda
    if len(el.ids_eventos) == 1:      # con varios va la lista completa (15/11: «eventos esta semana» mostró solo 1)
        entidades["evento"] = d.nombre(el.ids_eventos[0])
    ctx.decision = Decision(nombre_flujo, entidades, False, el.consulta, el.razon, "any3")
    try:
        ctx.promo = promociones.elegir(ctx, nombre_flujo)
        if ctx.promo:
            ctx.traza.paso("promocion_elegida", ctx.promo)
    except Exception as e:
        ctx.traza.alerta(f"regla de promociones falló: {e}")
        ctx.db.rollback()
    if datos is None and general:
        datos = await reunir_novedades(ctx)
    if datos is None:
        datos = await _datos_de_flujo(ctx, el, d, flujo_obj)
    if persona and el.accion == "locales":
        datos.hechos["profesional_que_busca"] = (
            "El cliente busca a un profesional por su nombre y, según la descripción, atiende en "
            + ", ".join(l.nombre for l in persona[:3]) + ". Dilo con claridad (sí atiende ahí), con lo que hace según "
            "los datos, y da el teléfono/WhatsApp del local para pedir la cita. No digas que no está registrado.")
    ctx.traza.paso("datos_reunidos", {"flujo": nombre_flujo, "hechos": datos.hechos,
                                      "adjuntos": [a.dict() for a in datos.adjuntos]})

    if datos.respuesta_directa:
        texto, crudo = flujo_obj.componer(ctx, datos, datos.respuesta_directa), ""
    else:
        crudo, texto = await _redactar(flujo_obj, ctx, datos)

    # ── Vigilante ──
    revision = {"intentos": []}
    # Presupuesto de tiempo: el cliente no puede esperar de más. Si ya se fue mucho tiempo, no se vigila
    # (las guardias de código de Any 2.0 siguen aplicando igual).
    gastado = time.monotonic() - ctx._any3_t0
    if gastado > 25:
        ctx.traza.alerta(f"sin vigilante: ya iban {gastado:.0f} s")
    elif not datos.meta.get("respaldo") and not datos.respuesta_directa:
        v = await vigilante.revisar(ctx, _para_vigilar(ctx, datos), texto, el.consulta)
        revision["intentos"].append(v.dict())
        ctx.traza.paso("vigilante", v.dict())
        if v.quitar and el.tambien:      # lo que el vigilante dice que no es, tampoco va como sugerencia
            fuera = {normalizar(n) for n in v.quitar}
            el.tambien = [i for i in el.tambien if normalizar(d.nombre(i)) not in fuera]
        if not v.ok and v.quitar and datos.meta.get("lista_equidad"):
            nuevo = _quitar_de_lista(ctx, datos, v.quitar, el.busqueda or el.consulta or ctx.mensaje)
            if nuevo is not None:
                ctx.traza.alerta(f"vigilante: se quitaron de la lista {v.quitar}")
                datos = nuevo
                ctx.traza.paso("datos_reunidos", {"flujo": nombre_flujo, "hechos": datos.hechos, "ajuste": "vigilante"})
                texto = flujo_obj.componer(ctx, datos, crudo) if crudo else texto
            elif v.gravedad != "grave":
                ctx.traza.alerta(f"vigilante quería quitar {v.quitar}, pero era demasiado: se deja la lista")
        if v.gravedad == "grave" and time.monotonic() - ctx._any3_t0 > 30:
            ctx.traza.alerta("el vigilante encontró un problema grave pero ya no hay tiempo de reescribir: "
                             "se usa la respuesta armada por código")
            plan_b = flujo_obj.respaldo(ctx, datos)
            if plan_b:
                texto = flujo_obj.componer(ctx, datos, plan_b)
                revision["final"] = "codigo_por_tiempo"
        elif v.gravedad == "grave":
            correccion = "; ".join(v.problemas) + (". " + v.correccion if v.correccion else "")
            crudo2, texto2 = await _redactar(flujo_obj, ctx, datos, correccion=correccion)
            v2 = await vigilante.revisar(ctx, _para_vigilar(ctx, datos), texto2, el.consulta) if crudo2 else \
                vigilante.Veredicto(ok=False, gravedad="grave", problemas=["el redactor no respondió"])
            revision["intentos"].append(v2.dict())
            ctx.traza.paso("vigilante_2", v2.dict())
            if v2.gravedad != "grave":
                texto = texto2
            else:
                plan_b = flujo_obj.respaldo(ctx, datos)
                if plan_b:
                    ctx.traza.alerta("vigilante rechazó dos veces: se usa la respuesta armada por código")
                    texto = flujo_obj.componer(ctx, datos, plan_b)
                    revision["final"] = "codigo"
                else:
                    ctx.traza.alerta("vigilante rechazó dos veces y no hay respuesta por código: se envía la corregida")
                    texto = texto2 or texto
                    revision["final"] = "corregida_sin_aprobar"
    texto = _eventos_completos(datos, texto)
    texto = _linea_tambien(el, d, texto)
    meta = dict(datos.meta)
    meta["any3"] = {"accion": el.accion, "ids": el.ids, "info_ids": el.info_ids, "revision": revision}
    return Respuesta(texto, nombre_flujo, datos.adjuntos, entidades={**entidades, **datos.entidades}, meta=meta)


# ── Salida (igual que Any 2.0) ────────────────────────────────────

_VACIO = re.compile(r"[ \t]*(?:[•·\-–]\s*)?(?:📸|📞|💬|👉|📲)?\s*\*?(?:instagram|whatsapp|tel[eé]fono|horario)\*?\s*:?\s*\*?\s*"
                    r"\(?(?:no disponible|no registrad[oa]|sin dato|n/?a)\)?\*?\.?[ \t]*", re.I)


_SOLO_ENLACES = re.compile(r"^\s*👉\s*https?://\S+(?:\s*·\s*📸?\s*https?://\S+)*\s*$")
_ENLACE_FALSO = re.compile(r"(?:https?://)?wa\.me/\d{0,11}(?:\.{2,}|…|x{2,}|X{2,})\S*")


def _limpiar_formato(t: str, es_lista: bool = True) -> str:
    """12/11 (traza de «Tennis»): quedaban líneas de WhatsApp/Instagram sueltas, sin nombre de local y repetidas, y
    enlaces cortados «wa.me/573...». Una línea que es SOLO enlaces se deja únicamente si va justo debajo de un
    «• *Local*» (así las pone la lista del sistema); los enlaces falsos se quitan siempre."""
    if not t:
        return t
    # 27/11: el vigilante pidió «adjunta la imagen» y el redactor pegó «📎 https://…/uploads/….jpg» en el texto;
    # las imágenes van aparte, un link a nuestras propias fotos nunca va en el texto
    t = re.sub(r"[^\S\n]*(?:📎|🖼️?|📷)?[^\S\n]*(?:\[[^\]\n]*\]\()?https?://\S+/uploads/\S+?\.(?:jpe?g|png|webp|gif)\)?",
               "", t, flags=re.I)
    # 24/11: la leyenda interna de la foto se colaba al texto: «(foto: JUMBO)», «*foto: Tru*»
    t = re.sub(r"\s*[(\[]\s*\*?foto:\s*[^)\]\n]{1,60}[)\]]", "", t, flags=re.I)
    t = re.sub(r"[:\s]*\*foto:\s*[^*\n]{1,60}\*", "", t, flags=re.I)
    salida, anterior, vistas = [], "", set()
    for linea in t.split("\n"):
        if _ENLACE_FALSO.search(linea):
            linea = _ENLACE_FALSO.sub("", linea)
            if not re.search(r"[A-Za-zÁÉÍÓÚáéíóú0-9]{3}", re.sub(r"[👉📸·()\s]|WhatsApp", "", linea)):
                continue
        if es_lista and _SOLO_ENLACES.match(linea):
            if not anterior.lstrip().startswith("•") or linea.strip() in vistas:
                continue
            vistas.add(linea.strip())
        salida.append(linea)
        if linea.strip():
            anterior = linea
    limpio = re.sub(r"\n{3,}", "\n\n", "\n".join(salida)).strip()
    return limpio


_HORA = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:a|p)\.?\s*m\b")


def _clave_actividad(act: str) -> str:
    from any.flujos.eventos import titulo_actividad
    return next((w for w in normalizar(titulo_actividad(act)).split() if len(w) >= 4), "")


def _actividad_esta(act: str, lineas_txt: list[str], repetidas: set = frozenset()) -> bool:
    """¿La respuesta nombra esta actividad del programa con su hora y su día? (01/12: «no se salte horarios»)."""
    clave = _clave_actividad(act)
    if not clave:
        return True
    cabeza = normalizar(act.split("—", 1)[0])
    h = _HORA.search(cabeza)
    dias = {int(x) for x in re.findall(r"\b(\d{1,2})/\d{1,2}", cabeza)}
    for l in lineas_txt:
        if clave not in l:
            continue
        if h:
            hh, mm = h.group(1), h.group(2) or "00"
            if not (f"{hh}:{mm}" in l or (mm == "00" and re.search(rf"\b{hh}\s*(?:a|p)\b", l))):
                continue
        if clave in repetidas and dias and not any(re.search(rf"\b0?{x}\b", l) for x in dias):
            continue
        return True
    return False


def _programa_completo(ficha: dict, texto: str, siempre: bool) -> str:
    """Si la respuesta da el programa (o es la programación del mes en la lista general) y le falta alguna actividad
    con su hora, el código la agrega tal cual está en los datos."""
    lista = ficha.get("programa_corto") or ficha.get("actividades_que_faltan") or []     # se agrega la línea corta
    acts = [a[len("HOY · "):] if a.startswith("HOY · ") else a for a in lista]
    if not acts or not texto:
        return texto
    lineas_txt = [normalizar(l) for l in texto.split("\n")]
    claves = [_clave_actividad(a) for a in acts]
    repetidas = {c for c in claves if claves.count(c) > 1}      # «Cineforo» dos veces: ahí también cuenta el día
    faltan = [a for a in acts if not _actividad_esta(a, lineas_txt, repetidas)]
    if not faltan or (not siempre and len(acts) - len(faltan) < max(2, len(acts) // 2)):
        return texto
    nuevas = [f"• {a}" for a in faltan]
    lineas = texto.split("\n")
    ult = max((i for i, l in enumerate(lineas) if l.lstrip().startswith("•")), default=None)
    if ult is None:
        return texto.rstrip() + "\n\n" + "\n".join(nuevas)
    return "\n".join(lineas[:ult + 1] + nuevas + lineas[ult + 1:])


def _eventos_completos(datos: Datos, texto: str) -> str:
    """12/11: en «¿qué eventos hay este mes?» se le pasó el Blackweekend. Si la respuesta es la lista general de
    eventos y alguno no aparece, el código lo agrega con sus datos (nunca se pierde uno)."""
    from any.flujos.eventos import es_programacion_del_mall
    uno = datos.hechos.get("evento")
    if isinstance(uno, dict) and uno.get("actividades_que_faltan"):
        return _programa_completo(uno, texto, siempre=False)
    evs = datos.hechos.get("eventos_vigentes")
    if not isinstance(evs, list) or uno or not texto:
        return texto
    for e in evs:
        if e.get("actividades_que_faltan") and es_programacion_del_mall(type("E", (), {"name": e.get("nombre")})):
            texto = _programa_completo(e, texto, siempre=True)
    plano = normalizar(texto)
    faltan = []
    for e in evs:
        clave = next((w for w in normalizar(e.get("nombre", "")).split() if len(w) >= 5), "")
        if clave and clave not in plano:
            partes = [e.get("fecha"), e.get("hora"), (f"en {e['lugar']}" if e.get("lugar") else "")]
            faltan.append(f"• *{e['nombre']}* – " + ", ".join(p for p in partes if p))
    if not faltan:
        return texto
    lineas = texto.split("\n")
    ult = max((i for i, l in enumerate(lineas) if l.lstrip().startswith("•")), default=None)
    if ult is None:
        return texto.rstrip() + "\n\n" + "\n".join(faltan)
    return "\n".join(lineas[:ult + 1] + faltan + lineas[ult + 1:])


def _linea_tambien(el, d, texto: str) -> str:
    """Los locales que podrían tenerlo pero NO lo declaran van aparte, sin afirmarlo (responder de lo que se sabe)."""
    if not el.tambien or not texto:
        return texto
    nombres = [d.locales[i].nombre for i in el.tambien if i in d.locales]
    if not nombres:
        return texto
    linea = ("También podrías preguntar en " + ", ".join(f"*{n}*" for n in nombres[:-1])
             + (" o " if len(nombres) > 1 else "") + f"*{nombres[-1]}*" + " (confírmalo con ellos por WhatsApp).")
    lineas = texto.split("\n")
    ult = max((i for i, l in enumerate(lineas) if l.strip().startswith(("👉", "•"))), default=None)
    if ult is None:
        return texto.rstrip() + "\n\n" + linea
    return "\n".join(lineas[:ult + 1] + [linea] + lineas[ult + 1:])


def _sin_datos_vacios(t: str) -> str:
    """«📸 Instagram: (no disponible)» en una ficha: si el cliente no lo pidió, el dato que falta no se escribe
    (regla de la persona; el examen del 11/11 mostró que el modelo a veces la rompe)."""
    nuevo = _VACIO.sub("", t)
    return re.sub(r"\n{3,}", "\n\n", nuevo).strip() if nuevo != t else t



def _salida(ctx, r: Respuesta, es_audio: bool) -> Respuesta:
    db, estado, traza = ctx.db, ctx.estado, ctx.traza
    r = guardias.revisar_salida(ctx, r)
    if ctx.promo and r.texto and r.responder and not r.meta.get("error"):
        try:
            r.texto, agregada = promociones.asegurar(ctx, ctx.promo, r.texto)
            r.meta["promo"] = {**ctx.promo["datos"], "agregada_por_codigo": agregada}
            traza.paso("promocion_mostrada", r.meta["promo"])
        except Exception as e:
            traza.alerta(f"no se pudo registrar la promoción: {e}")
            db.rollback()
    if r.texto:
        r.texto = guardias.corregir_lugares(guardias.nombres_en_mayuscula(ctx, r.texto))
        r.texto = _limpiar_formato(_sin_datos_vacios(r.texto), es_lista=bool(r.meta.get("lista_equidad")))
    guardias.aviso_privacidad(ctx, r)
    if r.entidades:
        estado.recordar(r.entidades)
        if "any3_ids" not in r.entidades:
            estado.ultimas_entidades.pop("any3_ids", None)
    estado.ultimo_flujo = r.flujo
    try:
        est.guardar_turno(db, ctx.telefono, ctx.nombre, "user", ("🎤 " + ctx.mensaje) if es_audio else ctx.mensaje,
                          ctx.ahora)
        for previo in r.previos:
            est.guardar_turno(db, ctx.telefono, ctx.nombre, "assistant", previo, ctx.ahora)
        if r.texto:
            est.guardar_turno(db, ctx.telefono, ctx.nombre, "assistant", r.texto, ctx.ahora)
        est.guardar_estado(db, estado, ctx.ahora)
    except Exception as e:
        log.error("Any 3.0: no se pudo guardar el turno: %s", e)
        db.rollback()
    traza.paso("salida", {"motor": "any3", "flujo": r.flujo, "caracteres": len(r.texto), "adjuntos": len(r.adjuntos)})
    r.meta["traza_id"] = traza.guardar(db, ctx.decision, r)
    r.meta["traza"] = traza.resumen()
    return r
