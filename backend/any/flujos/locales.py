"""
Flujo locales: buscar locales por lo que venden y dar la ficha de un local.

Dos modos, decididos en código:
  FICHA  el cliente nombró un local ("número de Jarris", "carta de 12b", "¿y People Plays?")
         → solo lo que pidió: teléfono, zona, horario, carta (foto, PDF o link), Instagram, foto.
  LISTA  el cliente busca algo ("tenis", "ropa para niños", "dónde comer hamburguesa")
         → TODOS los locales relevantes, en orden alfabético, con el mismo formato (equidad).
           La lista la arma el código; la IA solo escribe la frase de entrada y, si quiere, un cierre.

Cómo se eligen los locales de la lista:
  1. búsqueda por palabra completa con sinónimos (conocimiento/buscador.py);
  2. si hay varios candidatos, un juez IA descarta los que solo coinciden por casualidad
     (no puede agregar locales que no estén en los candidatos);
  3. si el juez falla, queda la selección determinista.
Nunca se muestran datos internos del local (responsable, notas de extra_info).
"""
from __future__ import annotations

import json
import re

from ..config import cfg
from ..conocimiento.buscador import (buscar_locales, conceptos, encontrar_local, seleccionar_relevantes,
                                     PALABRAS_DE_PEDIDO)
from .torre_medica import busca_salud
from ..conocimiento.catalogo import Local, locales, locales_por_numero, numero_en_texto
from ..conocimiento.texto import normalizar, palabras
from ..llm import completar
from ..nucleo.tipos import Adjunto, Contexto
from .base import Datos, Flujo, leer_prompt

MARCA_LISTA = "{LISTA}"
_MARCA_VARIANTES = re.compile(r"[\{\[][^\}\]\n]{0,60}?\b(?:LISTA|LIST|lista|list|Lista|List)\b[^\}\]\n]{0,80}[\}\]]")


def quitar_rubros_como_lugar(ctx, texto: str) -> str:
    """«Acércate a la zona Entidades Financieras y Cajeros»: los rubros son categorías de la web, no lugares.
    Se quita la frase que nombra un rubro (con 2+ palabras) como si fuera un sitio."""
    if not texto:
        return texto
    try:
        rubros = {normalizar(l.rubro) for l in locales(ctx.db) if l.rubro and len(l.rubro.split()) >= 3}
    except Exception:
        return texto
    # también el comienzo del rubro («zona de Entidades Financieras») y «área de servicios financieros»
    rubros |= {" ".join(r.split()[:2]) for r in rubros if len(r.split()[0]) >= 5}
    inventado = re.compile(r"\b(zona|area|seccion|sector) (de |del )?(los )?(servicios? )?(financier|bancari|entidades)")
    out, quitado = [], False
    for linea in texto.split("\n"):
        frases = re.split(r"(?<=[.!?])\s+", linea)
        def mala(f: str) -> bool:
            # 25/11: antes bastaba que la frase NOMBRARA un rubro de 3+ palabras («En MANTRA encuentras accesorios y
            # bisutería: bolsos, termos…») para borrarla, y se iba justo la respuesta. Ahora tiene que usarlo como
            # LUGAR: «la zona (de) Entidades Financieras», «el área de servicios financieros».
            n = normalizar(f.replace("*", ""))
            return bool(inventado.search(n)) or any(
                re.search(rf"\b(zona|area|seccion|sector|pasillo)\s+(?:de\s+|del\s+)?(?:la\s+|los\s+|las\s+)?{re.escape(r)}", n)
                for r in rubros)
        buenas = [f for f in frases if not mala(f)]
        if len(buenas) < len(frases):
            quitado = True
            buenas = [f for f in buenas if re.search(r"[^\W_]", f)]
            if not buenas:
                continue
        out.append(" ".join(buenas))
    if quitado:
        ctx.traza.alerta("frase que usaba un rubro de la web como lugar: se quitó")
        return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return texto


def quitar_locales_inventados(ctx, datos, texto: str) -> str:
    """11/11: «Quiero una manilla» → los datos traían solo Accesorios J&A y la IA agregó First Class, Koaj, Stop
    Jeans y Yoyo de mensajes anteriores. Toda línea que nombre (en *negrita*) un local que NO está en los datos de
    este turno se quita. La línea «De paso» (la novedad) no se toca."""
    if not texto:
        return texto
    try:
        catalogo_ = {normalizar(l.nombre): l.nombre for l in locales(ctx.db, incluir_torre=True)}
    except Exception:
        return texto
    # 03/12: «¿Al lado de qué local?» (hablando de Claro) → la respuesta nombraba a CLARO, que no venía en los datos
    # (venía Totto), se quitó la línea y quedó vacía («tuve un problema técnico»). El local del que se viene hablando
    # y los que nombra el cliente sí se pueden nombrar.
    recordado = str((getattr(getattr(ctx, "estado", None), "ultimas_entidades", None) or {}).get("local") or "")
    permitidos_txt = normalizar(json.dumps(datos.hechos, ensure_ascii=False, default=str)) + " " + \
        normalizar(" ".join(datos.meta.get("lista_equidad") or [])) + " " + normalizar(recordado) + " " + \
        normalizar(getattr(ctx, "mensaje", "") or "")
    salida, quitadas = [], []
    for linea in texto.split("\n"):
        if "de paso" in normalizar(linea):
            salida.append(linea)
            continue
        malos = [catalogo_[n] for n in (normalizar(x.strip(" .,:;!¡?¿")) for x in re.findall(r"\*([^*\n]{3,60})\*", linea))
                 if n in catalogo_ and n not in permitidos_txt]
        if malos:
            quitadas += malos
            continue
        salida.append(linea)
    if quitadas:
        nuevo = re.sub(r"\n{3,}", "\n\n", "\n".join(salida)).strip()
        if not re.search(r"[^\W_]", re.sub(r"(?im)^.*de paso.*$", "", nuevo)):
            ctx.traza.alerta(f"la respuesta nombraba locales que no estaban en los datos ({', '.join(quitadas)}), pero "
                             "quitarlos la dejaba vacía: se dejó")
            return texto
        ctx.traza.alerta(f"la respuesta nombraba locales que no estaban en los datos ({', '.join(quitadas)}): se quitaron")
        return nuevo
    return texto


_CANTIDAD = re.compile(r"(?i)(\*?)\b(\d{1,3})\b(\*?)(\s+)(locales|local|opciones|opción|opcion|tiendas|tienda|lugares|lugar|sitios|restaurantes|establecimientos)\b")


def corregir_cantidad(ctx, datos, texto: str) -> str:
    """«Tienes *2* locales que venden gomitas» cuando hay 1, «Tengo 5 opciones» cuando son 6: el número lo pone
    el código, contando lo que de verdad se muestra."""
    modo = datos.hechos.get("modo")
    if modo == "lista":
        n = len(datos.meta.get("lista_equidad") or [])
    elif modo == "ficha" and datos.meta.get("de_busqueda"):
        n = 1
    else:
        return texto
    if not n:
        return texto

    def poner(m):
        if int(m.group(2)) == n:
            return m.group(0)
        sust = m.group(5)
        if n == 1:
            sust = {"locales": "local", "opciones": "opción", "tiendas": "tienda", "lugares": "lugar", "sitios": "sitio",
                    "restaurantes": "restaurante", "establecimientos": "establecimiento"}.get(sust.lower(), sust)
        ctx.traza.alerta(f"la respuesta decía {m.group(2)} {m.group(5)} y son {n}: se corrigió")
        return f"{m.group(1)}{n}{m.group(3)}{m.group(4)}{sust}"
    return _CANTIDAD.sub(poner, texto)


_NEGACION = re.compile(r"(?i)\b(no hay|no tenemos|no contamos|no tengo registrad\w*|no existe|no encontr\w*)\b")


def no_negar_lo_que_hay(ctx, texto: str) -> str:
    """Si hay lista, la respuesta no puede abrir con «No hay un punto para el SOAT, pero…»: se cambia esa
    frase por una entrada positiva."""
    lineas = texto.split("\n")
    for i, linea in enumerate(lineas[:3]):
        frases = re.split(r"(?<=[.!?])\s+", linea)
        for j, f in enumerate(frases):
            if _NEGACION.search(f) and "{" not in f:
                frases[j] = "Te cuento dónde te pueden ayudar con eso:"
                lineas[i] = " ".join(frases)
                ctx.traza.alerta("la respuesta abría negando algo que sí está en la lista: se cambió la frase")
                return "\n".join(lineas)
    return texto


_AMBIGUAS = {"segur", "segura", "seguro", "mercad", "mercado", "merc", "viver", "comid", "ropa", "tienda"}

_NO_CLAVE = set("""
local locales tienda tiendas almacen almacenes negocio negocios centro comercial mall puente donde queda quedan
venden vende vendan venta comprar compro consigo encuentro conseguir alguna alguno algun hay tienen tiene tienes
quiero necesito busco buscando sucursal sucursales oficina oficinas informacion sobre hablame cuentame dame
favor gracias hola buenas buenos tardes noches dias cual cuales donde porque como cuando ustedes ellos para
pago pagos pagar hacer hago puedo pueden podria servicio servicios ubicado ubicada ubicados encuentra
encuentran queda quedan pasillo cliente clientes precio precios abierto abren cierran horario
""".split())


def palabras_clave(texto: str) -> list[str]:
    """Raíces de las palabras que de verdad dicen qué busca («seguros» → «segur»), sin palabras de relleno."""
    from ..conocimiento.texto import VACIAS
    out = []
    for w in palabras(normalizar(texto)):
        if len(w) < 4 or w in VACIAS or w in _NO_CLAVE:
            continue
        r = w[:-2] if len(w) >= 7 else (w[:-1] if len(w) >= 5 and w.endswith("s") else w)
        if r not in out:
            out.append(r)
    return out[:6]


def poner_lista(texto: str, lista: str) -> str:
    """Pone la lista donde el modelo escribió la marca ({LISTA}, {LIST}, [LISTA]…); si no la puso,
    después del primer párrafo y siempre ANTES de la línea "De paso"."""
    texto = _MARCA_VARIANTES.sub(MARCA_LISTA, (texto or "").strip())
    nombres = [normalizar(m) for m in re.findall(r"^• \*([^*]+)\*", lista, flags=re.M)]
    if nombres:   # el modelo no debe escribir la lista: sus viñetas con nombres de la lista se quitan
        texto = "\n".join(l for l in texto.split("\n")
                          if not (l.lstrip().startswith(("•", "-", "*")) and any(n in normalizar(l) for n in nombres)))
        texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
    if MARCA_LISTA in texto:
        antes, despues = texto.split(MARCA_LISTA, 1)
        return (antes.rstrip() + "\n" + lista + ("\n" + despues.lstrip() if despues.strip() else "")).replace(MARCA_LISTA, "").strip()
    if not texto:
        return lista
    lineas = texto.split("\n")
    i_paso = next((i for i, l in enumerate(lineas) if "de paso" in l.lower()), None)
    if i_paso is not None:
        cuerpo, cola = "\n".join(lineas[:i_paso]).strip(), "\n".join(lineas[i_paso:]).strip()
        return "\n".join(x for x in [cuerpo, lista] if x) + "\n\n" + cola
    partes = texto.split("\n\n", 1)
    return "\n\n".join([partes[0], lista] + partes[1:])
MAX_CANDIDATOS_JUEZ = 60

_PIDE = [
    ("ubicacion", r"\bnumero (?:de|del) (?:local|almacen|tienda)\b"),
    ("telefono", r"\b(numero|telefono|celular|whatsapp|wasap|contacto|llamar|escribir)\b"),
    ("carta", r"\b(carta|menu|catalogo|precios?)\b"),
    ("instagram", r"\b(instagram|insta|redes)\b"),
    ("foto", r"\b(fotos?|imagen|imagenes)\b"),
    ("horario", r"\b(horarios?|abren?|cierran?|hora)\b"),
    ("ubicacion", r"\b(donde|queda|quedan|ubicad[oa]|ubicacion|piso|nivel|zona)\b"),
    ("todo", r"\b(todo|cuentame|informacion|info)\b"),
]


def que_pide(entidad: str | None, mensaje: str) -> str | None:
    if entidad:
        e = normalizar(str(entidad))
        for nombre, patron in _PIDE:
            if nombre in e or re.search(patron, e):
                return nombre
    m = normalizar(mensaje)
    for nombre, patron in _PIDE:
        if re.search(patron, m):
            return nombre
    return None


def instagram_de(loc: Local) -> str | None:
    """El perfil de Instagram del local. Un link a un reel, una publicación o una página «popular» no es el
    perfil (Colchones Spring, Jumbo): no se manda."""
    for texto in (loc.carta_link or "", loc.descripcion or ""):
        for m in re.finditer(r"(?:https?://)?(?:www\.)?instagram\.com/[A-Za-z0-9_.\-/?=&%]+", texto):
            url = m.group(0).rstrip(".,)").split("?")[0]          # sin ?hl=es ni rastreadores
            if re.search(r"instagram\.com/(p|reel|reels|stories|popular|explore|tv)/", url):
                continue
            return url if url.startswith("http") else "https://" + url
    return None


def carta_de(loc: Local) -> tuple[str | None, str | None]:
    """(foto o PDF de la carta, link de la carta)."""
    archivo = loc.fotos.get("carta")
    link = loc.carta_link or None
    if link and re.search(r"instagram\.com|wa\.me/|whatsapp", link, re.I):
        link = None       # un Instagram o un WhatsApp no es la carta (el Instagram ya va aparte)
    return archivo, link


def _es_imagen(url: str | None) -> bool:
    return bool(url) and not url.lower().split("?")[0].endswith(".pdf")


# "Oficina", "¿qué oficinas tiene?", "dame el listado de oficinas y locales": todo el directorio de la Torre
_SOLO_OFICINAS = set("""
oficina oficinas y que cuales cual dame listado lista de las los hay tiene tienen el la en centro comercial locales
me puedes regalar pasame quiero ver todas todos directorio torre empresarial hola por favor
medica conocer sobre saber pues entonces bueno ok y empresas negocios hay
""".split())


# Lo que se pregunta DE un local (no otro producto): con estas palabras se sigue hablando del mismo local
_ATRIBUTOS = set("""
domicilio domicilios envio envios precio precios vale valen cuesta cuestan costo costos pago pagos pagar tarjeta
tarjetas nequi daviplata efectivo transferencia parqueadero abierto abierta cerrado hoy manana lunes martes
miercoles jueves viernes sabado sabados domingo domingos festivo festivos y el la los las de del en a que
tienen tiene tienes hay dan da ofrecen ofrece hacen hace manejan maneja aceptan acepta reciben recibe venden vende
puedo puede quiero necesito busco me te se lo le por favor si no tambien ustedes alli ahi
""".split())


def linea_lista(loc: Local, con_horario: bool = False) -> str:
    """• *Nombre* — Zona
         👉 WhatsApp · 📸 Instagram   (los dos contactos, siempre que existan)
         🕒 Horario                    (si preguntaron el horario: 27/11, ESSA)"""
    if loc.es_torre:     # oficinas de la Torre: piso y oficina, que es como las encuentran
        lugar = ", ".join(x for x in [loc.piso, f"oficina {loc.numero}" if loc.numero and loc.numero.upper() != "S/N" else ""] if x)
        linea = f"• *{loc.nombre}* — Torre Médica" + (f", {lugar}" if lugar else "")
    else:
        lugar = [x for x in [loc.zona, getattr(loc, "piso", None)] if x]
        if len(lugar) == 2 and normalizar(lugar[1]) in normalizar(lugar[0]):
            lugar = lugar[:1]                      # «Segundo Piso · Segundo piso»
        linea = f"• *{loc.nombre}*" + (f" — {' · '.join(lugar)}" if lugar else "")
    contactos = []
    if loc.whatsapp:
        contactos.append(f"👉 {loc.whatsapp}")
    elif loc.fijo:
        contactos.append(f"☎️ {loc.aviso_llamar}: {loc.fijo}")
    ig = instagram_de(loc)
    if ig:
        contactos.append(f"📸 {ig}")
    linea += ("\n   " + " · ".join(contactos) if contactos else "")
    if con_horario and loc.horario:
        linea += f"\n   🕒 {loc.horario}"
    return linea


def _quita_pedido(texto: str) -> str:
    return " ".join(p for p in palabras(texto) if p not in PALABRAS_DE_PEDIDO)


class Locales(Flujo):
    nombre = "locales"
    descripcion = ("buscar locales o productos (qué venden, dónde queda, teléfono, horario, carta, Instagram, "
                   "foto de un local), recomendaciones por categoría ('tenis', 'ropa para niños', 'dónde comer')")
    temperatura = 0.5
    max_tokens = 500

    # ── Reunir datos ──────────────────────────────────────────────

    async def reunir(self, ctx: Contexto) -> Datos:
        datos = await self._reunir(ctx)
        loc = datos.hechos.get("local") if datos.hechos.get("modo") == "ficha" else None
        if isinstance(loc, dict) and loc.get("nombre"):
            from .eventos import sumar_eventos_del_local
            from .sorteos_promos import sumar_promos_del_local
            sumar_eventos_del_local(ctx, loc["nombre"], datos)
            sumar_promos_del_local(ctx, loc["nombre"], datos)
        return datos

    async def _reunir(self, ctx: Contexto) -> Datos:
        datos = await self._reunir(ctx)
        # "¿qué restaurante está abierto a esta hora?", "horario de los almacenes de ropa": con datos reales
        if re.search(r"horario|abiert|abren|cierran|a esta hora|ahora mismo|todavia|aun estan", normalizar(ctx.mensaje)):
            try:
                from ..conocimiento.servicios import info_mall
                hg = info_mall(ctx.db).get("horario_general")
                if hg:
                    datos.hechos["horario_general_del_centro_comercial"] = hg
                dia = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][ctx.ahora.weekday()]
                datos.hechos["hora_actual"] = f"{dia} {ctx.ahora.strftime('%I:%M %p')}"
            except Exception:
                pass
        return datos

    async def _reunir(self, ctx: Contexto) -> Datos:
        d = ctx.decision
        ent = d.entidades if d else {}
        consulta = (d.consulta if d and d.consulta else ctx.mensaje)
        pide = que_pide(ent.get("pide"), ctx.mensaje)
        # «¿la de la barra?» tras pedir una carta: el modelo deja {"categoria": "carta"} en vez de {"pide": "carta"}.
        # «carta» no es un tipo de local: es lo que pide (si no, se buscaba «carta» y no se mandaba la de La Barra).
        if re.fullmatch(r"(?:la |el |las |los )?(?:carta|menu|catalogo)s?", normalizar(str(ent.get("categoria") or ""))):
            ent = {k: v for k, v in ent.items() if k != "categoria"}
            pide = pide or "carta"
        numero = numero_en_texto(ctx.mensaje)
        if numero:
            en_numero = locales_por_numero(ctx.db, numero)
            if len(en_numero) == 1:
                return self._ficha(en_numero[0], pide)
            if en_numero:
                return self._datos_lista(en_numero, f"local {numero}", pide)
        pal = set(palabras(normalizar(ctx.mensaje)))
        if pal & {"oficina", "oficinas", "torre"} and pal <= _SOLO_OFICINAS:
            # "Oficina", "¿qué oficinas tiene?": el directorio de la Torre Médica y Empresarial
            return self._datos_lista([l for l in locales(ctx.db) if l.es_torre], "oficinas de la Torre", pide)
        loc = self._local_nombrado(ctx, ent, consulta, pide)
        if loc:
            return self._ficha(loc, pide)
        nombrado = ent.get("local")
        if isinstance(nombrado, list):
            nombrado = nombrado[0] if len(nombrado) == 1 else None
        if nombrado and not ent.get("categoria") and not conceptos(str(nombrado), "locales") or \
                (nombrado and pide in ("ubicacion", "telefono", "horario", "instagram")):
            # Nombró un local que no existe tal cual («Polito»): antes se buscaba la pregunta entera y salían
            # 33 locales. Si hay un nombre parecido («Pololos») se da esa ficha preguntando si es ese.
            parecido = self._nombre_parecido(ctx.db, str(nombrado))
            if parecido:
                datos = self._ficha(parecido, pide)
                datos.hechos["nota"] = (f"El cliente escribió «{nombrado}», que no está tal cual. Lo más parecido es "
                                        f"{parecido.nombre}: dilo así («¿Te refieres a {parecido.nombre}?») y da sus datos.")
                ctx.traza.paso("nombre_parecido", {"escribio": nombrado, "es": parecido.nombre})
                return datos
            if not any(r.fuertes or r.nombre_exacto for r in buscar_locales(ctx.db, str(nombrado), incluir_torre=True)):
                consulta = str(nombrado)       # se busca SOLO el nombre, no «en qué pasillo está ubicado…»
        if getattr(ctx, "buscar_lo_que_escribio", False):
            consulta, ent = ctx.mensaje, {k: v for k, v in ent.items() if k != "local"}
        return await self._lista(ctx, ent, consulta, pide)

    @staticmethod
    def _nombre_parecido(db, nombre: str):
        """«Polito» → POLOLOS, «Zirus» ya lo encuentra el buscador. Solo nombres muy parecidos."""
        import difflib
        n = re.sub(r"[^a-z0-9ñ ]", "", normalizar(nombre)).strip()
        if len(n) < 4:
            return None
        todos = locales(db, incluir_torre=True)
        nombres = {re.sub(r"[^a-z0-9ñ ]", "", normalizar(l.nombre)).strip(): l for l in todos}
        cerca = difflib.get_close_matches(n, list(nombres), n=2, cutoff=0.72)
        if not cerca:   # «Polito» → «pololos»: un poco menos parecido, pero empieza igual
            cerca = [c for c in difflib.get_close_matches(n, list(nombres), n=2, cutoff=0.6) if c[:3] == n[:3]][:1]
        if not cerca:
            # contra la primera palabra del nombre («Pololos Kids» → «pololos»)
            primeras = {}
            for k, l in nombres.items():
                if k.split():
                    primeras.setdefault(k.split()[0], l)
            cerca2 = difflib.get_close_matches(n.split()[0], [p for p in primeras if len(p) >= 4], n=1, cutoff=0.75)
            return primeras[cerca2[0]] if cerca2 else None
        if len(cerca) == 2 and difflib.SequenceMatcher(None, n, cerca[0]).ratio() - \
                difflib.SequenceMatcher(None, n, cerca[1]).ratio() < 0.05:
            return None                       # dos igual de parecidos: no adivinar
        return nombres[cerca[0]]

    def _local_nombrado(self, ctx: Contexto, ent: dict, consulta: str, pide: str | None) -> Local | None:
        db = ctx.db
        recordado = ctx.estado.ultimas_entidades.get("local")
        # Lo que el cliente escribió manda: si nombra un local exacto ("FDS dame información"), es ese,
        # aunque el modelo haya creído que seguía hablando del anterior.
        if not ent.get("categoria"):
            exactos = [r for r in buscar_locales(db, ctx.mensaje) if r.nombre_exacto]
            if len(exactos) == 1:
                return exactos[0].local
        if ent.get("local"):
            loc = encontrar_local(db, str(ent["local"]), incluir_torre=False) or \
                encontrar_local(db, str(ent["local"]), incluir_torre=True)       # "Benítez abogados" es de la Torre
            if loc and recordado and normalizar(loc.nombre) == normalizar(recordado):
                otro = self._otro_local_por_producto(db, ctx.mensaje, loc)
                if otro is not False:
                    if otro is None:
                        ctx.buscar_lo_que_escribio = True     # la lista sale de SUS palabras, no de la reescritura
                    return otro         # "¿dan clases de zumba?" después del gimnasio → RUMBATERAPIA, no el gimnasio
            if loc:
                return loc
        for texto in (() if ent.get("categoria") else (consulta,)):   # "unos tennis" ≠ el local Tennis
            exactos = [r for r in buscar_locales(db, texto) if r.nombre_exacto]
            if len(exactos) == 1:
                return exactos[0].local
        # "¿y el horario?" justo después de hablar de un local (pero no si el cliente nombró OTRO local)
        nombro_otro = ent.get("local") and recordado and normalizar(str(ent["local"])) != normalizar(recordado)
        plural = re.search(r"\b(locales|tiendas|restaurantes|almacenes|negocios|cuales|cuantos)\b", normalizar(ctx.mensaje))
        if recordado and pide and not plural and not nombro_otro and not ent.get("categoria") and \
                ctx.decision and ctx.decision.es_seguimiento:
            return encontrar_local(db, recordado, incluir_torre=False)
        return None

    def _otro_local_por_producto(self, db, mensaje: str, actual: Local):
        """El modelo suele pegarle al mensaje el local del que se venía hablando. Si lo que el cliente pide
        (zumba, yoga…) lo declara OTRO local y no este, se responde con ese otro. False = seguir con el actual;
        un Local = ese; None = varios (va la lista)."""
        if normalizar(actual.nombre) in normalizar(mensaje):
            return False
        palabras_msg = [w for w in palabras(normalizar(mensaje)) if w not in _ATRIBUTOS]
        if not palabras_msg:
            return False
        res = [r for r in buscar_locales(db, " ".join(palabras_msg), incluir_servicios=False) if r.fuertes]
        if not res:
            return False
        mx = max(len(r.fuertes) for r in res)
        tops = [r.local for r in res if len(r.fuertes) == mx]
        if any(l.id == actual.id for l in tops):
            return False
        return tops[0] if len(tops) == 1 else None

    def _ficha(self, loc: Local, pide: str | None) -> Datos:
        hechos = {"modo": "ficha", "lo_que_pide": pide or "general", "local": loc.ficha(completa=True)}
        datos = Datos(hechos=hechos, entidades={"local": loc.nombre},
                      meta={"telefonos_validos": [loc.telefono] if loc.telefono else []})
        if pide == "carta":
            archivo, link = carta_de(loc)
            if archivo:
                es_pdf = archivo.lower().split("?")[0].endswith(".pdf")
                datos.adjuntos.append(Adjunto(tipo="documento" if es_pdf else "imagen", url=archivo,
                                              nombre_archivo=f"Carta {loc.nombre}.pdf" if es_pdf else None,
                                              leyenda=f"Carta de {loc.nombre}"))
                hechos["carta"] = "se adjunta la carta"
                if link:
                    hechos["carta_link"] = link
            elif link:
                hechos["carta_link"] = link
            else:
                hechos["carta"] = ("la carta de este local no la tengo a la mano: dilo así, con calidez (NUNCA «no está "
                                   "cargada» ni «en nuestro sistema»); si tiene Instagram, dile que ahí puede ver sus "
                                   "productos, y ofrece su WhatsApp para pedirla")
        elif pide == "instagram":
            ig = instagram_de(loc)
            web = carta_de(loc)[1]
            if ig:
                hechos["instagram"] = ig
            elif web:
                # 30/12 («link de miyaki»): sin Instagram pero con página web, se da la página (el centro comercial
                # pidió que de Miyaki se diera la web en vez del Instagram)
                hechos["instagram"] = "este local no tiene Instagram: da su página web"
                hechos["pagina_web"] = web
            else:
                hechos["instagram"] = "no tengo el Instagram de este local: dilo y ofrece su WhatsApp"
        elif pide == "foto":
            foto = next((f for f in (loc.fotos.get("portada"), loc.fotos.get("otra")) if _es_imagen(f)), None)
            if foto:
                datos.adjuntos.append(Adjunto(tipo="imagen", url=foto, leyenda=loc.nombre))
            else:
                hechos["foto"] = "no tengo foto de este local"
        # Al hablar de un local concreto va su foto de portada (para que lo reconozcan) y su Instagram
        if pide != "foto" and not any(a.tipo == "imagen" for a in datos.adjuntos):
            portada = loc.fotos.get("portada")
            if _es_imagen(portada):
                datos.adjuntos.append(Adjunto(tipo="imagen", url=portada, leyenda=loc.nombre))
        ig = instagram_de(loc)
        if ig and "instagram" not in hechos:
            hechos["instagram"] = ig
        return datos

    async def _lista(self, ctx: Contexto, ent: dict, consulta: str, pide: str | None) -> Datos:
        db = ctx.db
        termino = str(ent.get("categoria") or "") or consulta
        res = buscar_locales(db, termino)
        if not res and termino != consulta:
            termino, res = consulta, buscar_locales(db, consulta)
        # "firma de contadores", "asesoría tributaria": no son locales comerciales sino oficinas de la Torre.
        # Si una oficina de la Torre cubre MÁS de lo pedido que cualquier local comercial, se responde con la Torre.
        todos_res = buscar_locales(db, termino, incluir_torre=True)
        if any(r.nombre_exacto for r in todos_res) and not any(r.nombre_exacto for r in res):
            res = [r for r in todos_res if r.nombre_exacto]     # nombró (casi) a una oficina de la Torre
        con_torre = [r for r in todos_res if r.fuertes]
        mejor_torre = max((len(r.fuertes) for r in con_torre if r.local.es_torre), default=0)
        mejor_local = max((len(r.fuertes) for r in res if r.fuertes), default=0)
        if any(r.nombre_exacto for r in res):
            pass                    # nombró un local u oficina: es ese, no se compara con nadie
        elif mejor_torre > mejor_local:
            res = con_torre
        elif mejor_torre and mejor_torre == mejor_local and not busca_salud(f"{ctx.mensaje} {termino}"):
            # empate: un local y una oficina de la Torre ofrecen lo mismo («seguros» → Gopass y EPS Sura): van los dos
            ids = {r.local.id for r in res}
            res = res + [r for r in con_torre if r.local.es_torre and len(r.fuertes) == mejor_torre and r.local.id not in ids]

        # "¿De qué locales tienes Instagram / carta?" sin decir de qué tipo
        if pide in ("carta", "instagram") and not conceptos(_quita_pedido(ctx.mensaje), "locales"):
            return self._conteo(db, pide)

        relevantes = seleccionar_relevantes(res)
        seleccion = [r.local for r in relevantes]
        # candidatos que no entraron por palabras pero son del grupo mayor ("vestido" → otras tiendas de ropa)
        ids = {l.id for l in seleccion}
        mx = max((len(r.fuertes) for r in relevantes), default=0)
        if len(seleccion) >= 3 and mx >= 2:
            extra = []   # "ropa para niños": ya cumplen las dos cosas; no se abre a toda la ropa
        else:
            extra = [r.local for r in res if r.local.id not in ids and (r.cercanos or r.fuertes)]
        nombrado_exacto = any(r.nombre_exacto for r in relevantes)
        if 1 <= len(seleccion) < 4 and mx > 0 and not nombrado_exacto:
            ids = {l.id for l in seleccion} | {l.id for l in extra}
            amplios = [l for l in self._candidatos_amplios(ctx, termino)[0] if l.id not in ids]
            fuertes = getattr(ctx, "_fuertes_amplios", set())
            seleccion += [l for l in amplios if l.id in fuertes]       # Gopass dice «SOAT»: va seguro
            extra += [l for l in amplios if l.id not in fuertes]
        if nombrado_exacto:
            pass                    # el nombre manda: ni juez ni candidatos amplios
        elif seleccion and mx == 0:
            # Nadie declara venderlo: solo lo menciona su descripción ("gimnasio" en un parque infantil).
            # No es seguro: el juez decide si de verdad lo ofrecen; si dice que ninguno, no hay.
            juzgado = await self._juez(ctx, termino, [], (seleccion + extra)[:MAX_CANDIDATOS_JUEZ])
            # Si el juez falló, una mención de pasada en la descripción no basta («sucursal de Davivienda» →
            # People Plays porque su descripción dice «sucursal física»): sigue la red de seguridad.
            seleccion = juzgado if juzgado is not None else []
        elif len(seleccion) + len(extra) >= 4:
            juzgado = await self._juez(ctx, termino, seleccion, extra[:MAX_CANDIDATOS_JUEZ])
            if juzgado:
                seleccion = juzgado
        if pide == "carta":
            seleccion = [l for l in seleccion if any(carta_de(l))]
        elif pide == "instagram":
            seleccion = [l for l in seleccion if instagram_de(l)]

        seleccion = sorted({l.id: l for l in seleccion}.values(), key=lambda l: normalizar(l.nombre))
        if not seleccion:
            red = await self._red_de_seguridad(ctx, termino, pide)
            if red:
                return red
            parecidos = self._consultorios_parecidos(db, f"{ctx.mensaje} {termino}")
            if parecidos:
                # «Odonto Vital» no está, pero hay consultorios de odontología en la Torre: se ofrecen esos
                from .torre_medica import linea_consultorio
                datos = self._datos_lista(parecidos, termino, pide)
                lineas = {l.nombre: linea_consultorio(l) for l in parecidos}
                datos.meta.update(lista="\n".join(lineas.values()), lineas_equidad=lineas, lista_equidad=list(lineas))
                datos.hechos["nota"] = (f"No hay un local o consultorio con ese nombre en el centro comercial. Dilo en una frase (sin «no lo tengo registrado») y "
                                        f"ofrece estos consultorios de la Torre Médica que hacen algo parecido.")
                if len(termino.split()) > 4:      # no recordar la pregunta entera como «categoría»
                    datos.entidades.pop("categoria", None)
                return datos
            # Ya no se le pasa la lista de rubros: el modelo la usaba como lugar («la zona Entidades Financieras»)
            return Datos(hechos={"modo": "sin_resultados", "busqueda": termino,
                                 "linea_centro_comercial": "317 432 0138 · https://wa.me/573174320138"},
                         entidades={"categoria": termino} if len(termino.split()) <= 4 else {})
        if len(seleccion) == 1:
            # Un solo local ("¿hay gimnasio?" → GIMNASIO CAJASAN): va su ficha completa, con foto de portada
            datos = self._ficha(seleccion[0], pide)
            datos.entidades["categoria"] = termino
            if not any(r.nombre_exacto for r in relevantes):
                # 11/11 «Gomitas»: la IA escribió «tienes 2 locales que venden gomitas:» y no puso ninguno
                datos.meta["de_busqueda"] = True
                datos.hechos["nota"] = (f"Buscó «{termino}»: {seleccion[0].nombre} lo tiene. Dilo así («en "
                                        f"{seleccion[0].nombre} encuentras …») y da su ficha. NO digas que es el único, "
                                        f"no des una cantidad y no nombres otros locales.")
            return datos
        return self._datos_lista(seleccion, termino, pide)

    async def _red_de_seguridad(self, ctx: Contexto, termino: str, pide: str | None) -> Datos | None:
        """Antes de decir «no hay», se busca en TODO: locales, oficinas de la Torre y la información oficial del
        centro comercial, por raíz de palabra y en la descripción. Así no se niega algo que sí existe
        («seguros» → Gopass vende SOAT; «sucursal de Davivienda» → el cajero Davivienda)."""
        db = ctx.db
        texto = f"{ctx.mensaje} {termino}"
        lista_amplia, claves = self._candidatos_amplios(ctx, termino)
        candidatos: dict[int, Local] = {l.id: l for l in lista_amplia}
        sel: list[Local] = []
        if candidatos:
            extra = sorted({r for c in conceptos(texto, "locales") for r in c.raices if len(r) >= 4})
            busca = f"{termino} (también cuenta lo que ofrezca: {', '.join(extra)})" if extra else termino
            fuertes = getattr(ctx, "_fuertes_amplios", set())
            seguros_ = [l for l in candidatos.values() if l.id in fuertes]
            posibles_ = [l for l in candidatos.values() if l.id not in fuertes]
            juzgado = await self._juez(ctx, busca, seguros_, posibles_[:MAX_CANDIDATOS_JUEZ])
            sel = juzgado if juzgado is not None else seguros_
        from .servicios_mall import _PIDE_FINANCIERO, entidades_financieras
        from ..conocimiento.buscador import buscar_conocimiento
        info = [f.dict() for f in buscar_conocimiento(db, texto, k=3)]
        enteras = [w for w in palabras(normalizar(texto)) if len(w) >= 4 and w not in _NO_CLAVE]
        if enteras:         # palabra completa en la información oficial («Davivienda» → «Cajeros automáticos»)
            from ..conocimiento.buscador import fragmentos_del_mall
            from ..conocimiento.texto import VACIAS
            frags = fragmentos_del_mall(db)
            for w in [w for w in enteras if w not in VACIAS]:
                base = w[:-1] if w.endswith("s") else w
                hits = [f for f in frags if re.search(rf"\b{re.escape(base)}s?\b", normalizar(f"{f.titulo} {f.contenido}"))]
                if len(hits) <= 4:
                    for f in hits:
                        if f.titulo not in {i.get("titulo") for i in info}:
                            info.append(f.dict())
        info = info[:4]
        fin = entidades_financieras(db) if _PIDE_FINANCIERO.search(normalizar(texto)) else []
        if fin:
            sel = [l for l in sel if normalizar(l.nombre) not in {normalizar(e["nombre"]) for e in fin}]
        if not sel and not info and not fin:
            ctx.traza.paso("red_de_seguridad", {"claves": claves, "candidatos": len(candidatos), "resultado": "nada"})
            return None
        ctx.traza.paso("red_de_seguridad", {"claves": claves, "locales": [l.nombre for l in sel],
                                            "info": [i.get("titulo") for i in info], "financieras": [e["nombre"] for e in fin]})
        if sel:
            datos = self._datos_lista(sel, termino, pide)
            from .torre_medica import linea_consultorio
            lineas = {l.nombre: (linea_consultorio(l) if l.es_torre else linea_lista(l)) for l in
                      sorted(sel, key=lambda l: normalizar(l.nombre))}
            datos.meta.update(lista="\n".join(lineas.values()), lineas_equidad=lineas, lista_equidad=list(lineas))
        else:
            datos = Datos(hechos={"modo": "info_relacionada", "busqueda": termino}, entidades={})
        if info:
            datos.hechos["info_oficial_relacionada"] = info
        if fin:
            datos.hechos["entidades_financieras_del_centro_comercial"] = fin
        datos.hechos["nota"] = ("Esto SÍ está en la información del centro comercial y responde lo que busca: preséntalo. "
                                "PROHIBIDO decir que no hay o que no tenemos algo que aparece aquí. Si el local exacto que "
                                "nombró no está, dilo en una frase y ofrece esto.")
        if len(termino.split()) > 4:
            datos.entidades.pop("categoria", None)
        return datos

    @staticmethod
    def _candidatos_amplios(ctx: Contexto, termino: str) -> tuple[list, list]:
        """Todo local u oficina que mencione lo buscado (o un sinónimo) en su nombre, productos o descripción."""
        db = ctx.db
        texto = f"{ctx.mensaje} {termino}"
        from ..conocimiento.buscador import _grupo_modificador, _RAIZ_MODIF
        # «niños», «mujer», «colegio» dicen PARA QUIÉN, no qué: no traen candidatos (antes «carrito para niños»
        # metía a Offcorss y Tomaticos porque su texto dice «niños»)
        claves = [c for c in palabras_clave(texto) if not any(c.startswith(r) or r.startswith(c) for r in _RAIZ_MODIF if len(r) >= 3)]
        especificas = []
        from ..conocimiento.buscador import PALABRAS_GENERICAS
        cons = conceptos(texto, "locales")
        declaradas = {p for r in buscar_locales(db, texto, incluir_torre=True) for p in (r.fuertes or [])}
        concretos = [c for c in cons if normalizar(c.palabra) not in PALABRAS_GENERICAS and not _grupo_modificador(c)
                     and c.palabra in declaradas]
        if concretos:      # «quiero comer TACOS»: «comer» no puede meter a todos los restaurantes
            claves = [k for k in claves if not any(normalizar(c.palabra).startswith(k) for c in cons if c not in concretos)]
        for c in (concretos or cons):          # sinónimos del grupo («seguros» → soat, póliza, aseguradora)
            if c.grupo and not _grupo_modificador(c):
                raices = [r for r in sorted(c.raices) if len(r) >= 4]
                claves += [r for r in raices if r not in claves]
                # una palabra del grupo escrita en la descripción («SOAT») cuenta como que lo ofrece,
                # salvo las que tienen otro sentido común («seguro» = sin peligro)
                especificas += [r for r in raices if r not in _AMBIGUAS]
        claves = claves[:16]
        candidatos: dict[int, Local] = {}
        fuertes: set[int] = set()
        for r in buscar_locales(db, texto, incluir_torre=True):
            if r.fuertes or r.cercanos or r.nombre_exacto:
                candidatos[r.local.id] = r.local
        if claves:
            todos = locales(db, incluir_torre=True, incluir_servicios=False)
            campos = {l.id: normalizar(f"{l.nombre} {' '.join(l.productos)} {l.descripcion or ''}") for l in todos}
            for c in claves:
                # palabra completa (con hasta 3 letras de plural/género): «sombr» (sombras) no es «sombreros»
                hits = [l for l in todos if re.search(rf"\b{re.escape(c)}\w{{0,3}}\b", campos[l.id])]
                if len(hits) > 12:      # «pago» sale en casi todas las descripciones: no dice nada
                    continue
                for l in hits:
                    candidatos.setdefault(l.id, l)
                    if c in especificas and len(c) >= 4:
                        fuertes.add(l.id)     # dice «SOAT» o «póliza» con todas las letras: sí es de seguros
        ctx._fuertes_amplios = fuertes
        ctx._claves_amplias = claves
        return list(candidatos.values())[:MAX_CANDIDATOS_JUEZ], claves

    @staticmethod
    def _consultorios_parecidos(db, texto: str) -> list:
        """Consultorios de salud de la Torre que comparten la raíz de una palabra de salud del mensaje
        («odonto» → odontología, «dermato» → dermatología)."""
        from .torre_medica import busca_salud, es_de_salud
        if not busca_salud(texto):
            return []
        raices = {w[:5] for w in palabras(normalizar(texto)) if len(w) >= 5 and busca_salud(w)}
        if not raices:
            return []
        torre = [l for l in locales(db) if l.es_torre and es_de_salud(l)]
        sel = [l for l in torre if any(r in normalizar(f"{l.nombre} {' '.join(l.productos)}") for r in raices)]
        return sorted(sel, key=lambda l: normalizar(l.nombre))[:10]

    def _datos_lista(self, seleccion: list, termino: str, pide: str | None) -> Datos:
        seleccion = sorted({l.id: l for l in seleccion}.values(), key=lambda l: normalizar(l.nombre))
        # 27/11: «¿en qué horario me atienden en la ESSA?» (dos ESSA) → la lista salía sin horario, el vigilante la
        # rechazó dos veces y quedó la de respaldo, también sin horario. Si piden horario, va en cada línea.
        lineas = {l.nombre: linea_lista(l, con_horario=(pide == "horario")) for l in seleccion}
        hechos = {
            "modo": "lista", "busqueda": termino, "cantidad": len(seleccion),
            "locales_para_tu_contexto": [{"nombre": l.nombre, "rubro": l.rubro, "que_vende": ", ".join(l.productos[:8]),
                                          "horario": (l.horario or "")[:120]}
                                         for l in seleccion[:40]],
            "como_escribir": f"Escribe una frase corta de entrada; luego, en una línea sola, escribe exactamente "
                             f"{MARCA_LISTA} (ahí el sistema pone la lista completa con zona y WhatsApp); "
                             f"opcional: una línea final corta. NO escribas tú los locales.",
        }
        if pide:
            hechos["lo_que_pide"] = pide
        if pide == "horario":
            hechos["como_escribir"] += " El horario de cada local ya va en la lista (🕒): no lo repitas."
        if pide == "carta":
            hechos["filtro"] = ("Los locales de la lista tienen carta o menú en línea (por eso están). Dilo así: "
                                "\"estos tienen carta\" y que te pidan la de cuál. No digas que TODOS los del centro "
                                "comercial la tienen ni que no hay cartas.")
        return Datos(hechos=hechos, entidades={"categoria": termino},
                     meta={"lista_equidad": [l.nombre for l in seleccion], "lineas_equidad": lineas,
                           "lista": "\n".join(lineas.values()),
                           "telefonos_validos": [l.telefono for l in seleccion if l.telefono]})

    def _conteo(self, db, pide: str) -> Datos:
        todos = locales(db, incluir_torre=False, incluir_servicios=False)
        con = [l.nombre for l in todos if (instagram_de(l) if pide == "instagram" else any(carta_de(l)))]
        return Datos(hechos={"modo": "conteo", "que": pide, "cantidad": len(con), "ejemplos": sorted(con)[:12],
                             "como_escribir": "Di de cuántos locales lo tienes y pregunta de cuál le interesa. "
                                              "No pegues todos los links."})

    async def _juez(self, ctx: Contexto, busqueda: str, seguros: list[Local], posibles: list[Local]) -> list[Local] | None:
        """
        La IA revisa la lista, pero la equidad manda:
          - los SEGUROS (encontrados por lo que declaran vender) se quedan, salvo que sean claramente un error;
          - de los POSIBLES (del grupo mayor) solo entran los que de verdad venden lo buscado.
        Solo puede elegir entre esos nombres: no puede agregar locales.
        """
        claves = getattr(ctx, "_claves_amplias", None) or palabras_clave(busqueda)

        def fila(l: Local) -> str:
            desc = l.descripcion or ""
            d = normalizar(desc)
            m = next((m for c in claves for m in [re.search(rf"\b{re.escape(c)}", d)] if m), None)
            trozo = desc[max(0, m.start() - 70): m.start() + 90] if m and m.start() > 120 else desc[:160]
            return f"- {l.nombre} | {l.rubro} | {', '.join(l.productos[:12])} | {trozo}"
        texto = (f"BUSCA: {busqueda}\n\nSEGUROS (se quedan salvo error claro):\n" + ("\n".join(map(fila, seguros)) or "(ninguno)")
                 + "\n\nPOSIBLES (entran solo si de verdad lo venden):\n" + ("\n".join(map(fila, posibles)) or "(ninguno)"))
        try:
            import asyncio
            r = await asyncio.wait_for(          # el juez es una mejora: si el proveedor se cuelga, no esperamos 20 s
                completar(cfg().modelo_de_flujo("locales"),
                          [{"role": "system", "content": leer_prompt("flujos/locales_juez.md")},
                           {"role": "user", "content": texto}],
                          json_salida=True, temperatura=0, max_tokens=900, razonamiento="low"), timeout=8)
            ctx.traza.llm("juez_locales", r)
            j = r.json()
        except Exception as e:   # el juez es una mejora: si falla por lo que sea, manda la selección por palabras
            ctx.traza.alerta(f"juez de locales falló, se usa la selección por palabras: {e}")
            return None
        excluir = {normalizar(str(n)) for n in j.get("excluir") or []}
        agregar = {normalizar(str(n)) for n in j.get("agregar") or []}
        quedan = [l for l in seguros if normalizar(l.nombre) not in excluir]
        entran = [l for l in posibles if normalizar(l.nombre) in agregar]
        if seguros and len(quedan) < len(seguros) / 2:   # quitar más de la mitad de lo seguro no es una poda, es un error
            ctx.traza.alerta(f"el juez quería quitar {len(seguros) - len(quedan)} de {len(seguros)} locales: se ignora la poda")
            quedan = seguros
        ctx.traza.paso("juez_locales", {"quitados": [l.nombre for l in seguros if l not in quedan],
                                        "agregados": [l.nombre for l in entran], "razon": j.get("razon")})
        return quedan + entran   # [] = el juez revisó y ninguno sirve; None = el juez falló

    # ── Componer ──────────────────────────────────────────────────

    def componer(self, ctx: Contexto, datos: Datos, texto: str) -> str:
        texto = quitar_rubros_como_lugar(ctx, texto)
        texto = quitar_locales_inventados(ctx, datos, texto)
        if datos.hechos.get("modo") in ("lista", "info_relacionada"):
            texto = no_negar_lo_que_hay(ctx, texto)
        lista = datos.meta.get("lista")
        if lista:
            texto = poner_lista(texto, lista)
        else:      # sin lista, una marca {LISTA} que dejó la IA no puede llegar al cliente
            texto = re.sub(r"\n{3,}", "\n\n", _MARCA_VARIANTES.sub("", texto).replace(MARCA_LISTA, "")).strip()
        return corregir_cantidad(ctx, datos, texto)

    def respaldo(self, ctx: Contexto, datos: Datos) -> str | None:
        h = datos.hechos
        if h.get("modo") == "lista":
            return f"Estos son los locales que encontré:\n{MARCA_LISTA}"
        if h.get("modo") == "ficha":
            l = h["local"]
            partes = [f"*{l['nombre']}*" + (f" queda en {l['zona']}" if l.get("zona") else "") + "."]
            # 25/11 («¿qué productos ofrecen en Mantra?»): el respaldo salía sin lo que vende, que era la pregunta
            vende = [v.strip() for v in str(l.get("que_vende") or "").split(",")
                     if v.strip() and not normalizar(v).startswith(("donde ", "pasillo ", "plazoleta ", "paseo "))
                     and normalizar(v.strip()) != normalizar(l["nombre"])]
            if vende:
                partes.append("🛍️ Qué vende: " + ", ".join(dict.fromkeys(vende[:14])) + ".")
            if l.get("horario"):
                partes.append(f"🕒 Horario: {l['horario']}")
            if l.get("whatsapp"):
                partes.append(f"👉 {l['whatsapp']}")
            elif l.get("solo_telefono_fijo"):
                num = l['solo_telefono_fijo'].split(' (')[0]
                partes.append(f"☎️ Su número es solo para llamadas: {num}." if "solo para llamadas" in l["solo_telefono_fijo"]
                              else f"☎️ Solo tiene número fijo: {num}, puedes llamar ahí.")
            return "\n".join(partes)
        return None