"""
Flujo servicios del mall: horario general, dirección y pin, parqueadero, wifi,
baños, cajeros, mascotas, punto de información y demás info general.
Los datos salen de mall_info, info_points y la base de conocimiento (panel).
"""
from __future__ import annotations
import re

from ..conocimiento.buscador import buscar_conocimiento, conceptos
from ..conocimiento.servicios import info_mall
from ..conocimiento.texto import normalizar
from ..llm import Herramienta
from ..nucleo.tipos import Adjunto, Contexto
from .base import Datos, Flujo


_PIDE_FINANCIERO = re.compile(r"\bbanc|\bcajer|financ|sucursal|davivienda|bancolombia|banco de bogota|nequi|daviplata|efecty|cooperativ|corresponsal|credito|prestamo|consignar|consignacion|"
                              r"retirar plata|retiro de dinero|giros?\b|envio de dinero|pagar (?:recibos|facturas)")
_ES_FINANCIERO = re.compile(r"entidades financieras|servicios financieros|cooperativa|corresponsal|bancari|\bbanco\b|ahorro y credito")


def entidades_financieras(db) -> list[dict]:
    from ..conocimiento.catalogo import locales
    out = []
    for l in locales(db, incluir_torre=True, incluir_servicios=False):
        t = normalizar(f"{l.rubro or ''} {' '.join(l.productos)} {(l.descripcion or '')[:200]}")
        if _ES_FINANCIERO.search(t):
            d = {"nombre": l.nombre, "zona": l.zona, "que_hace": ", ".join(l.productos[:8])[:200]}
            if l.piso:
                d["piso"] = l.piso
            if l.whatsapp:
                d["whatsapp"] = l.whatsapp
            out.append(d)
    return sorted(out, key=lambda d: normalizar(d["nombre"]))[:12]


# Palabras que no distinguen una foto de otra («Cajero Bancolombia» vs «Cajero Davivienda»: lo que cuenta es el banco)
_GENERICAS_FOTO = {"cajero", "cajeros", "automatico", "automaticos", "foto", "fotos", "banco", "bancos", "oficina",
                   "local", "punto", "zona", "entrada", "del", "de", "la", "el", "los", "las", "y", "en", "al"}
MAX_FOTOS = 4


def fotos_de_conocimiento(db, frags: list, mensaje: str) -> list[Adjunto]:
    """21/12: fotos que el centro comercial subió en el panel a una respuesta de Conocimiento (ej. los cajeros).
    Si preguntan por uno en particular («cajero Bancolombia»), solo la foto con ese nombre; si preguntan en
    general («¿dónde hay cajeros?»), todas las de la respuesta principal, cada una con su nombre."""
    from ..conocimiento.fotos import fotos_con_nombre
    t = set(re.findall(r"\w+", normalizar(mensaje)))
    candidatos = [f for f in frags if f.fuente == "conocimiento" and f.id]
    elegidas: list[tuple[str, str]] = []
    for f in candidatos:
        for url, nombre in fotos_con_nombre(db, "knowledge", f.id):
            distintivas = {w for w in re.findall(r"\w+", normalizar(nombre)) if len(w) >= 3 and w not in _GENERICAS_FOTO}
            if distintivas and distintivas & t:
                elegidas.append((url, nombre))
    if not elegidas and frags and frags[0].fuente == "conocimiento" and frags[0].id:
        elegidas = fotos_con_nombre(db, "knowledge", frags[0].id)
    return [Adjunto(tipo="imagen", url=url, leyenda=nombre) for url, nombre in elegidas[:MAX_FOTOS]]


def poner_fotos(datos: Datos, fotos: list[Adjunto]) -> None:
    """Pone las fotos de conocimiento en la respuesta (reemplaza las que hubiera) y le avisa al redactor."""
    datos.adjuntos = [a for a in datos.adjuntos if a.tipo != "imagen"] + fotos
    datos.hechos.pop("fotos_que_se_envian", None)
    if fotos:
        nombres = [a.leyenda for a in fotos if a.leyenda]
        datos.hechos["fotos_que_se_envian"] = (
            f"Con tu respuesta se envían {len(fotos)} foto(s)" + (f": {', '.join(nombres)}" if nombres else "") +
            ". Puedes decir «te comparto la foto» en una frase; NO pongas links de las fotos.")


class ServiciosMall(Flujo):
    nombre = "servicios_mall"
    descripcion = ("información general del centro comercial: horario general, dirección y cómo llegar, "
                   "parqueadero (tarifas, mensualidad, horas gratis por compras, cargadores para carros eléctricos), wifi, "
                   "baños, cajeros automáticos, mascotas, "
                   "punto de información, tarjetas bono regalo, auditorio y salones para eventos, pisos/niveles")
    temperatura = 0.4

    def _consulta(self, ctx: Contexto) -> str:
        d = ctx.decision
        partes = [d.consulta if d and d.consulta else ctx.mensaje]
        if d and d.entidades.get("servicio"):
            partes.append(str(d.entidades["servicio"]))
        return " ".join(partes)

    async def reunir(self, ctx: Contexto) -> Datos:
        consulta = self._consulta(ctx)
        frags = buscar_conocimiento(ctx.db, consulta, k=4)
        info = info_mall(ctx.db)
        grupos = {c.grupo for c in conceptos(consulta, "servicios") if c.grupo}
        hechos = {"fragmentos_relevantes": [f.dict() for f in frags]}
        from ..conocimiento.texto import normalizar
        if __import__("re").search(r"cuant\w* (locales|tiendas)|numero de (locales|tiendas)|(locales|tiendas) (hay|tiene)",
                                   normalizar(ctx.mensaje)):
            from ..conocimiento.catalogo import locales
            todos = locales(ctx.db)
            hechos["cantidad_de_locales"] = {"locales_comerciales": len([l for l in todos if not l.es_torre and not l.es_servicio]),
                                             "oficinas_y_consultorios_de_la_torre": len([l for l in todos if l.es_torre])}
        datos = Datos(hechos=hechos, entidades={"servicio": sorted(grupos)} if grupos else {})
        poner_fotos(datos, fotos_de_conocimiento(ctx.db, frags, ctx.mensaje))
        if _PIDE_FINANCIERO.search(normalizar(f"{ctx.mensaje} {consulta}")):
            # «¿Qué bancos hay?»: además de los cajeros, los locales financieros (corresponsal, cooperativa…).
            # Antes solo salía el dato de los cajeros y Any decía «no hay sucursales» sin saberlo.
            fin = entidades_financieras(ctx.db)
            if fin:
                hechos["entidades_financieras_del_centro_comercial"] = fin
                hechos["como_responder_bancos"] = (
                    "EMPIEZA por lo que SÍ hay: los cajeros y estas entidades financieras (nombre, zona si viene, qué "
                    "hacen y WhatsApp si viene). Si preguntan por la sucursal de un banco o un servicio que no aparece "
                    "aquí, dilo en media frase DESPUÉS («sucursal como tal no hay aquí, pero…»), nunca como primera "
                    "frase ni como «no hay». Si una entidad no trae zona, no inventes dónde queda. Los cajeros solo sirven "
                    "para retirar y consultar: nunca digas que en un cajero se hacen giros, pagos o envíos.")
        if "horario" in grupos and info.get("horario_general"):
            hechos["horario_general"] = info["horario_general"]
        if "parqueadero" in grupos and info.get("parqueadero"):
            hechos["parqueadero_oficial"] = info["parqueadero"]     # tal cual lo escribió el centro comercial
        if "wifi" in grupos and info.get("wifi"):
            hechos["wifi_oficial"] = info["wifi"]
        # El pin y la dirección del centro comercial solo cuando preguntan por EL CENTRO COMERCIAL. «¿Dónde están
        # los cajeros?» es dentro del mall: antes mandaba el pin de El Puente (15/11).
        pide_el_mall = "ubicacion" in grupos and (not (grupos - {"ubicacion"}) or re.search(
            r"\b(direccion|como (llego|llegar|se llega)|mapa|pin|ubicacion del (centro|mall|cc)|"
            r"donde (queda|esta|es) (el )?(centro comercial|el puente|mall|cc))\b", normalizar(ctx.mensaje)))
        if pide_el_mall:
            hechos["direccion"] = info.get("direccion") or "no tengo la dirección exacta"
            if info.get("latitud") and info.get("longitud"):
                datos.adjuntos.append(Adjunto(tipo="ubicacion", latitud=info["latitud"], longitud=info["longitud"],
                                              titulo=info.get("nombre", "Centro Comercial El Puente"),
                                              direccion=info.get("direccion", "")))
        sin_dato = {"wifi": not info.get("wifi"), "cajero": True, "baño": True}
        faltan = [g for g in ("wifi", "cajero", "baño") if g in grupos and sin_dato[g]]
        if faltan and not frags and len(grupos - set(faltan) - {"punto_informacion"}) == 0:
            # Nadie cargó ese dato: respuesta fija y honesta (la IA tendía a afirmar "sí, hay wifi gratis")
            que = {"wifi": "del wifi", "cajero": "de los cajeros", "baño": "de la ubicación de los baños"}
            datos.respuesta_directa = (f"No tengo información {' ni '.join(que[g] for g in faltan)} del centro "
                                       f"comercial. El personal del centro comercial te orienta, o escribe a la línea "
                                       f"*317 432 0138* 👉 https://wa.me/573174320138")
            return datos
        if not frags and len(hechos) == 1:
            hechos["nota"] = "No hay información verificada para esta pregunta."
            hechos["linea_centro_comercial"] = "317 432 0138 · https://wa.me/573174320138"
        return datos

    def herramientas(self, ctx: Contexto) -> list[Herramienta]:
        db = ctx.db
        return [Herramienta(
            nombre="buscar_info_mall",
            descripcion="Busca en la información oficial del centro comercial (servicios, políticas, horarios, "
                        "puntos de interés). Úsala solo si los datos entregados no responden la pregunta.",
            parametros={"type": "object", "properties": {"consulta": {"type": "string"}}, "required": ["consulta"]},
            funcion=lambda consulta: {"resultados": [f.dict() for f in buscar_conocimiento(db, consulta, k=4)]},
        )]

    def respaldo(self, ctx, datos):
        frags = datos.hechos.get("fragmentos_relevantes") or []
        if frags:
            return frags[0]["contenido"]
        return None