"""
Pruebas por secciones de Any 2.0 (sin clave de IA y sin WhatsApp).
Cada sección se prueba sola: texto, búsqueda, adaptadores de modelos,
router, guardias, privacidad, entrada de Meta y el recorrido completo.

Uso (desde backend/, con DATABASE_URL apuntando a una copia de la base):
    python -m any.evals.pruebas            # todas
    python -m any.evals.pruebas guardias   # solo las que contienen "guardias" en el nombre
También funcionan con pytest si está instalado.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback

os.environ.setdefault("ANY_LLM_ROUTER", "simulado:x")
os.environ.setdefault("ANY_LLM_FLUJOS", "simulado:x")
os.environ.setdefault("ANY_LLM_VISION", "simulado:x")


def _db():
    from models.database import SessionLocal
    import models.store, models.store_photo, models.cine_funcion, models.marketing  # noqa: F401,E401
    return SessionLocal()


def _correr(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── Texto ─────────────────────────────────────────────────────────

def test_ajustes_prueba_jefe():
    """Lo que falló en la prueba del 26/10: cancélalo, De paso repetido, salón, nombre solo, Benítez."""
    from any.flujos.domicilios import _quiere_cancelar
    assert _quiere_cancelar("cancelalo") and _quiere_cancelar("Cancélalo por favor") and _quiere_cancelar("anúlalo")
    assert _quiere_cancelar("cancelar") and not _quiere_cancelar("no lo canceles") and not _quiere_cancelar("una pizza")
    from any.nucleo import promociones
    class _C:  # contexto mínimo para asegurar()
        telefono, ahora = "prueba-promo", __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        db = _db()
    texto, agregada = promociones.asegurar(_C, {"entity_type": "marketing", "entity_id": 0,
                                                "datos": {"tipo": "promocion", "nombre": "20% OFF"}},
                                           "Precios...\n\nDe paso: aprovecha el 20 % OFF hasta el 31/10")
    assert not agregada and texto.count("De paso") == 1
    from any.nucleo.router import regla_salon_eventos
    assert regla_salon_eventos("quiero alquilar un salón para una graduación")
    assert regla_salon_eventos("Quiero hacer una capacitacion en el centro comercial")
    assert regla_salon_eventos("cuanto vale el auditorio")
    assert not regla_salon_eventos("qué eventos hay") and not regla_salon_eventos("quiero hacer un pedido")
    from any.conocimiento.buscador import encontrar_local
    from any.conocimiento.catalogo import locales
    db = _db()
    nombres = {l.nombre for l in locales(db)}
    if "Benítez y Bravo Abogados" in nombres:
        assert encontrar_local(db, "Benítez abogados").nombre == "Benítez y Bravo Abogados"


def test_borrado_de_datos_flexible():
    from any.nucleo.guardias import confirma_borrado, pide_borrado
    for m in ["borrar mis datos", "eliminar datos", "quiero que borren mi información", "borra mi historial"]:
        assert pide_borrado(m), m
    assert not pide_borrado("quiero eliminar un pedido") and not pide_borrado("borrador de tesis")
    for m in ["sí, eliminar", "si borralos", "sí", "dale", "bórralos", "eliminalos", "si por favor"]:
        assert confirma_borrado(m), m
    for m in ["no", "mejor no", "no los borres", "espera", "qué películas hay"]:
        assert not confirma_borrado(m), m


def test_categoria_web_no_dice_que_vende():
    from any.conocimiento.catalogo import _rubro_y_productos
    rubro, prods = _rubro_y_productos("Calzado, Marroquinería y Accesorios, Bolsos, carteras, MANTRA", "MANTRA")
    assert rubro == "Calzado, Marroquinería y Accesorios" and prods == ["Bolsos", "carteras"]
    from any.nucleo.guardias import nombres_en_mayuscula
    class _C:
        db = _db()
    t = nombres_en_mayuscula(_C, "¡Claro! *Tennis* https://wa.me/573001112233")
    assert t.startswith("¡Claro!") and "*TENNIS*" in t and "wa.me/573001112233" in t


def test_cliente_con_nombre_de_usuario_sin_numero():
    """Meta 2026: un cliente con nombre de usuario puede escribir sin número (solo su ID de usuario)."""
    from any.entrada import extraer_mensajes
    from any.nucleo import estado as est
    p = {"entry": [{"changes": [{"value": {
        "contacts": [{"profile": {"name": "Laura"}, "user_id": "CO.13491208655302741918"}],
        "messages": [{"from_user_id": "CO.13491208655302741918", "id": "w1", "type": "text", "text": {"body": "hola"}}]}}]}]}
    m = extraer_mensajes(p)[0]
    assert m["telefono"] == "CO.13491208655302741918" and m["nombre"] == "Laura"
    db = _db()
    clave = est.clave_de_bsuid(db, m["telefono"])
    assert len(clave) == 20 and est.bsuid_de_clave(clave) == "CO.13491208655302741918"
    from services.whatsapp import _destino
    assert _destino(clave) == {"recipient": "CO.13491208655302741918"} and _destino("573001112233") == {"to": "573001112233"}


def test_oficina_por_numero():
    from any.conocimiento.catalogo import numero_en_texto, numeros_de
    assert numeros_de("201-204") == {201, 202, 203, 204} and numeros_de("503, 509 y 512") == {503, 509, 512}
    assert numeros_de("208-209-210 / 301-302") == {208, 209, 210, 301, 302} and numeros_de("205_") == {205}
    assert numero_en_texto("Y en la oficina 506 q consultorio queda?") == 506 and numero_en_texto("506") == 506
    assert numero_en_texto("el número es 318 522 1963") is None and numero_en_texto("cuesta $506") is None


def test_piso_de_la_torre():
    from any.nucleo.router import piso_en_texto
    assert piso_en_texto("Pero cuáles hay en el quinto piso") == 5 and piso_en_texto("qué hay en el piso 2") == 2
    assert piso_en_texto("5to piso") == 5 and piso_en_texto("piso 1") is None and piso_en_texto("hola") is None


def test_plazoleta_guanenta():
    from any.nucleo.guardias import corregir_lugares
    assert corregir_lugares("3:00 p.m. · Plazaleta Guamerá") == "3:00 p.m. · Plazoleta Guanentá"
    assert corregir_lugares("en la Plazuela Guanenta") == "en la Plazoleta Guanentá"
    assert corregir_lugares("Pasillo Barichara") == "Pasillo Barichara"


def test_guardia_no_cambia_zonas_reales_ni_plurales():
    from any.nucleo.guardias import revisar_salida, formato_whatsapp
    from any.nucleo.tipos import Respuesta
    from any.nucleo.trazas import Traza
    class _C:
        db = _db(); traza = Traza("x", "x", "prueba"); historial = []
    t = revisar_salida(_C, Respuesta("*X* está en el Pasillo Charalá. Punto de Información (Pasillo Barichara)", "locales")).texto
    assert "Pasillo Charalá" in t and "Pasillo Barichara" in t
    assert formato_whatsapp("• * *Locales:* 10 am").startswith("• *Locales:*")


def test_misa_no_es_hoy_un_martes():
    from any.conocimiento.vigencia import recurrencia
    assert recurrencia(None, "Todos los Domingos.") == ("todos los domingos", {6})
    assert recurrencia("31/10/2026") is None and recurrencia(None, "Día de la carrera") is None


def test_directorio_de_areas_y_audio():
    from any.conocimiento.areas import area_para
    assert area_para("Quiero poner una queja a la gerencia")["area"] == "Gerencia"
    assert area_para("quiero arrendar un local")["area"] == "Dirección Comercial"
    assert area_para("qué eventos hay") is None and area_para("hola") is None
    from any.entrada import extraer_mensajes
    p = {"entry": [{"changes": [{"value": {"contacts": [{"profile": {"name": "Ana"}, "wa_id": "573001112233"}],
        "messages": [{"from": "573001112233", "id": "w9", "type": "audio",
                      "audio": {"id": "MEDIA1", "mime_type": "audio/ogg; codecs=opus", "voice": True}}]}}]}]}
    m = extraer_mensajes(p)[0]
    assert m["tipo"] == "audio" and m["media_id"] == "MEDIA1" and "ogg" in m["mime"]


def test_queja_a_la_gerencia_no_es_emergencia():
    import asyncio
    from any.flujos import FLUJOS
    from any.nucleo.tipos import Decision
    from any.nucleo.trazas import Traza
    class _C:
        db = _db(); mensaje = "quiero poner una queja a la gerencia"; telefono = "prueba-queja-g"
        decision = Decision("emergencia_queja", {"tipo": "queja"}, False, mensaje, "x", "regla"); traza = Traza("x", "x", "prueba")
    d = asyncio.run(FLUJOS["emergencia_queja"].reunir(_C))
    assert d.hechos["tipo_detectado"] == "queja" and "telefono" not in d.hechos["area_que_atiende"] \
        and d.hechos["area_que_atiende"]["correo"] == "gerencia@elpuente.com.co"   # sin número (05/11)


def test_fijo_no_tiene_whatsapp():
    from any.conocimiento.texto import link_whatsapp, telefono_fijo
    assert link_whatsapp("315 694 5386") == "https://wa.me/573156945386"
    assert link_whatsapp("7244097") is None and telefono_fijo("7244097") == "(607) 724 4097"
    assert link_whatsapp("6077245818") is None and telefono_fijo("6077245818") == "(607) 724 5818"
    assert telefono_fijo("018000971903") == "01 8000 971 903"
    assert link_whatsapp("31051117207") is None and telefono_fijo("31051117207") is None   # celular mal escrito
    assert telefono_fijo("3156945386") is None


def test_texto_palabra_completa():
    from any.conocimiento.texto import contiene_frase, raiz
    assert not contiene_frase("comer", "centro comercial")          # grieta del sistema viejo
    assert not contiene_frase("niño", "Americanino")
    assert not contiene_frase("bar", "barbería")
    assert contiene_frase("zapatos", "venta de zapato deportivo")
    assert raiz("niñas") == raiz("niño") and raiz("bebés") == raiz("bebé") and raiz("tenis") == "tenis"


def test_texto_link_whatsapp():
    from any.conocimiento.texto import link_whatsapp
    assert link_whatsapp("321 918 1497") == "https://wa.me/573219181497"
    assert link_whatsapp("+57 321-918-1497") == "https://wa.me/573219181497"
    assert link_whatsapp("Teléfono:") is None and link_whatsapp("") is None


# ── Catálogo y búsqueda ───────────────────────────────────────────

def test_catalogo_sin_basura():
    from any.conocimiento.catalogo import invalidar, locales
    invalidar()
    db = _db()
    nombres = [l.nombre for l in locales(db)]
    assert nombres, "la base de prueba no tiene locales"
    assert not any(n.strip().lower().startswith("teléfono") for n in nombres)
    torre = [l for l in locales(db) if l.es_torre]
    assert all(l.piso is None or l.piso.lower().startswith("piso") for l in torre)
    assert all(not l.zona.lower().startswith(("nivel", "piso")) for l in locales(db))


def test_busqueda_locales():
    from any.conocimiento.buscador import buscar_locales
    db = _db()
    r = buscar_locales(db, "Me regalas el número de Jarris")
    assert r and r[0].local.nombre.replace("’", "").replace("'", "") == "Jarris" and r[0].nombre_exacto
    tenis = [x.local.nombre.lower() for x in buscar_locales(db, "tenis para correr")[:8]]
    assert "people plays" in tenis and "d'italy tennis" in tenis
    comer = [x.local.nombre for x in buscar_locales(db, "quiero comer")]
    assert "Administración" not in comer                           # "comer" ≠ "comercial"
    assert all(not x.local.es_torre for x in buscar_locales(db, "pediatra"))


def test_busqueda_conocimiento():
    from any.conocimiento.buscador import buscar_conocimiento
    db = _db()
    assert buscar_conocimiento(db, "dónde hay baños")[0].titulo == "Baños"
    assert buscar_conocimiento(db, "puedo entrar con mi perro")[0].titulo == "Mascotas"
    assert buscar_conocimiento(db, "hay wifi")[0].titulo == "WiFi"
    assert buscar_conocimiento(db, "xyzzy qwerty") == []


# ── Adaptadores de modelos (con un servidor falso) ────────────────

def _falso_httpx(modulo, respuesta: dict, capturado: dict):
    import httpx

    def manejar(request):
        capturado["url"] = str(request.url)
        capturado["cuerpo"] = json.loads(request.content)
        capturado["cabeceras"] = dict(request.headers)
        return httpx.Response(200, json=respuesta)

    original = httpx.AsyncClient

    class Cliente(original):
        def __init__(self, *a, **k):
            k["transport"] = httpx.MockTransport(manejar)
            super().__init__(*a, **k)
    modulo.httpx.AsyncClient = Cliente
    return lambda: setattr(modulo.httpx, "AsyncClient", original)


def test_llm_openai_compat_herramientas():
    from any.llm import openai_compat as oc
    from any.llm.base import Herramienta
    os.environ["GROQ_API_KEY"] = "clave-falsa"
    cap = {}
    restaurar = _falso_httpx(oc, {"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "buscar", "arguments": "{\"q\": \"tenis\"}"}}]}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 7}}, cap)
    try:
        h = Herramienta("buscar", "busca", {"type": "object", "properties": {"q": {"type": "string"}}}, lambda q: q)
        r = _correr(oc.ClienteOpenAICompat("groq", "openai/gpt-oss-120b").completar(
            [{"role": "user", "content": "hola"}], [h], razonamiento="low"))
    finally:
        restaurar()
        os.environ["GROQ_API_KEY"] = ""
    assert cap["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert cap["cuerpo"]["tools"][0]["function"]["name"] == "buscar"
    assert cap["cuerpo"]["reasoning_effort"] == "low"
    assert cap["cabeceras"]["authorization"] == "Bearer clave-falsa"
    assert r.llamadas[0].argumentos == {"q": "tenis"} and r.tokens_entrada == 50


def test_llm_openai_gpt5_sin_temperatura():
    from any.llm.openai_compat import ClienteOpenAICompat
    os.environ["OPENAI_API_KEY"] = "x"
    c = ClienteOpenAICompat("openai", "gpt-5-mini")
    cuerpo = c._cuerpo([{"role": "user", "content": "hola"}], None, True, 0.3, 500, None)
    os.environ["OPENAI_API_KEY"] = ""
    assert "temperature" not in cuerpo and cuerpo["max_completion_tokens"] == 500
    assert cuerpo["response_format"] == {"type": "json_object"}


def test_llm_anthropic_traduccion():
    from any.llm import anthropic as an
    sistema, msgs = an._traducir([
        {"role": "system", "content": "eres Any"},
        {"role": "user", "content": "tenis"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "buscar", "arguments": "{\"q\":\"tenis\"}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "{\"locales\": []}"},
    ])
    assert sistema == "eres Any"
    assert msgs[1]["content"][0]["type"] == "tool_use" and msgs[1]["content"][0]["input"] == {"q": "tenis"}
    assert msgs[2]["role"] == "user" and msgs[2]["content"][0]["type"] == "tool_result"


def test_llm_json_tolerante():
    from any.llm.base import LLMRespuesta
    assert LLMRespuesta(texto='```json\n{"flujo": "cine"}\n```').json() == {"flujo": "cine"}
    assert LLMRespuesta(texto='Claro: {"flujo": "locales"} listo').json() == {"flujo": "locales"}


def test_llm_respaldo():
    from any.llm import registro
    os.environ["ANY_LLM_RESPALDO"] = "simulado:respaldo"
    os.environ["GROQ_API_KEY"] = ""
    try:
        r = _correr(registro.completar("groq:openai/gpt-oss-120b", [{"role": "user", "content": "hola"}]))
    finally:
        os.environ["ANY_LLM_RESPALDO"] = ""
    assert r.modelo == "simulado:respaldo"


# ── Router ────────────────────────────────────────────────────────

def test_router_emergencia_por_regla():
    from any.nucleo.router import regla_emergencia
    assert regla_emergencia("me robaron el celular en el baño")
    assert regla_emergencia("perdí a mi hijo")
    assert regla_emergencia("hay una persona herida")
    assert not regla_emergencia("quiero comprar un robot de juguete")
    assert not regla_emergencia("dónde venden ropa")


def test_router_tema_nombrado_gana():
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.router import decidir
    from any.nucleo.trazas import Traza

    class E:
        flujo_activo, ultimo_flujo, ultimas_entidades = None, "cine", {}

    class C:
        pass
    c = C()
    c.mensaje, c.historial, c.estado, c.traza = "Hay promociones", [], E(), Traza("x", "x", "prueba")
    c.imagen, c.db = None, _db()
    simulado.MANEJADOR = lambda m, h, j: LLMRespuesta(texto=json.dumps({"flujo": "cine", "es_seguimiento": True}),
                                                      modelo="simulado:x")
    try:
        d = _correr(decidir(c))
    finally:
        simulado.MANEJADOR = None
    assert d.flujo == "sorteos_promos"


# ── Guardias ──────────────────────────────────────────────────────

class _TrazaFalsa:
    def __init__(self, detalle=None):
        self.pasos = [{"paso": "datos_reunidos", "detalle": detalle or {}}]
        self.alertas = []

    def alerta(self, t):
        self.alertas.append(t)

    def paso(self, *a):
        pass


class _Ctx:
    def __init__(self, detalle=None):
        self.traza = _TrazaFalsa(detalle)


def test_guardias_formato():
    from any.nucleo.guardias import formato_whatsapp
    t = formato_whatsapp("## Locales\n**Jarris** está aquí\n---\n| Local | Zona |\n|---|---|\n| Jarris | Vélez |\n- uno")
    assert "#" not in t and "**" not in t and "---" not in t and "|" not in t
    assert "*Jarris*" in t and "• Jarris — Vélez" in t and "• uno" in t


def test_guardias_pisos_y_telefonos():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    ctx = _Ctx({"telefono": "3219181497"})
    r = revisar_salida(ctx, Respuesta("Queda en el Piso 1, Pasillo Barichara.\nLlama al 3219181497\n"
                                      "O al 3009998877", "locales"))
    assert "Piso 1" not in r.texto and "Pasillo Barichara" in r.texto
    assert "3219181497" in r.texto and "3009998877" not in r.texto
    assert len(ctx.traza.alertas) == 2
    torre = revisar_salida(_Ctx(), Respuesta("El consultorio queda en el piso 3.", "torre_medica"))
    assert "piso 3" in torre.texto


def test_guardias_emergencia_y_vacio():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    r = revisar_salida(_Ctx(), Respuesta("Tranquilo, te ayudo.", "emergencia_queja", meta={"tipo": "emergencia"}))
    assert "Barichara" in r.texto and "317 432 0138" in r.texto and "seguridad" in r.texto
    assert revisar_salida(_Ctx(), Respuesta("", "conversacion")).texto


def test_guardias_equidad():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    r = revisar_salida(_Ctx(), Respuesta("• *Badelei* — Plaza Principal", "locales",
                                         meta={"lista_equidad": ["Badelei", "Popsy"],
                                               "lineas_equidad": {"Popsy": "• *Popsy* — Paseo de la Cruz"}}))
    assert "Popsy" in r.texto


def test_guardias_nombres_mal_copiados():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    ctx = _Ctx({"hechos": {"eventos": [{"nombre": "Concurso de Disfraces", "lugar": "Plazoleta Guanentá"}],
                           "locales": [{"nombre": "La Poporra  Burger"}, {"nombre": "LA POPORRA DRINKS"}]}})
    r = revisar_salida(ctx, Respuesta("El concurso es en la Plazaleta Guamerá. También LA POPORRA DRINKS.", "eventos"))
    assert "Plazoleta Guanentá" in r.texto and "LA POPORRA DRINKS" in r.texto


def test_guardias_precios_inventados():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    ctx = _Ctx({"hechos": {"tarifas_de_hoy": [{"general": "$18.000", "vip": "$25.000"}], "promo": "20% OFF"}})
    r = revisar_salida(ctx, Respuesta("• General: $18.000 · VIP $ 25.000\n• Combo Popcorn: $8.000\n"
                                      "• Con tarjeta: 10 % de descuento\nAfiliados: 20% OFF", "cine"))
    assert "$18.000" in r.texto and "25.000" in r.texto and "20% OFF" in r.texto
    assert "Popcorn" not in r.texto and "10 %" not in r.texto


def test_guardias_pulido_25_10():
    """Errores vistos en producción el 25/10."""
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    ctx = _Ctx({"hechos": {"sorteo": {"nombre": "El Latido Millonario", "premio": "$13.000.000"},
                           "lugar": {"nombre": "El Puente"}, "parqueadero": "Carro $3.000 la hora"}})
    # "el Punto de Información" no se "corrige" a "El Puente"
    r = revisar_salida(ctx, Respuesta("Regístrala en el Punto de Información (Pasillo Barichara).", "sorteos_promos"))
    assert "Punto de Información" in r.texto and "Puente de" not in r.texto
    # "$13 millones" es el mismo premio que "$13.000.000"
    r = revisar_salida(ctx, Respuesta("De paso: El Latido Millonario, premio de $13 millones.", "locales"))
    assert "13 millones" in r.texto
    r = revisar_salida(ctx, Respuesta("De paso: El Latido Millonario, premio de $13\u202f000\u202f000.", "locales"))
    assert "Latido" in r.texto
    # piso con ordinal, voseo y la marca del pasillo partida
    r = revisar_salida(ctx, Respuesta("Pagas en los módulos del 2.º piso. Recibís un número. Ve al *Pasillo Barichar*a.",
                                      "servicios_mall"))
    assert "piso" not in r.texto and "recibes" in r.texto.lower() and "Barichara*." in r.texto
    # si se quita la línea de un precio inventado, no queda la frase de entrada colgando
    r = revisar_salida(ctx, Respuesta("El parqueadero cuesta:\nMoto $9.999 la hora.\nCarro $3.000 la hora.", "servicios_mall"))
    assert "cuesta:" not in r.texto or "•" in r.texto


def test_guardias_ronda_3():
    from any.nucleo.guardias import revisar_salida
    from any.nucleo.tipos import Respuesta
    ctx = _Ctx({"hechos": {"evento": {"nombre": "La Santa Misa"}}})
    r = revisar_salida(ctx, Respuesta("*La Santa Misa* es a las 11:30 a.m.", "eventos"))
    assert r.texto.startswith("*La Santa Misa*")                         # los asteriscos no se rompen
    r = revisar_salida(ctx, Respuesta("Hay vacunación. {Lista: Piso ?, Consultorio X}\n• *FOSCAL*", "torre_medica"))
    assert "{" not in r.texto and "FOSCAL" in r.texto


def test_servicio_sin_datos_no_lo_inventa():
    from any.flujos.servicios_mall import ServiciosMall
    from any.nucleo.tipos import Decision
    from any.nucleo.trazas import Traza

    class E:
        flujo_activo, ultimo_flujo, ultimas_entidades = None, None, {}

    class C:
        pass
    c = C()
    c.mensaje, c.historial, c.estado, c.traza = "hay wifi?", [], E(), Traza("x", "x", "prueba")
    c.db = _db()
    c.decision = Decision("servicios_mall", {"servicio": "wifi"}, False, "hay wifi?")
    d = _correr(ServiciosMall().reunir(c))
    from any.conocimiento.servicios import info_mall
    if not info_mall(c.db).get("wifi") and not d.hechos.get("fragmentos_relevantes"):
        assert d.respuesta_directa and "No tengo información de el wifi" not in d.respuesta_directa
        assert "wifi" in d.respuesta_directa


def test_lista_con_marca_mal_escrita():
    from any.flujos.locales import poner_lista
    lista = "• *A*\n• *B*"
    t = poner_lista("Te paso los locales:\n{LIST}\nDe paso: algo.", lista)
    assert "{LIST" not in t and t.index("• *A*") < t.index("De paso")
    t = poner_lista("Te paso los locales.\nDe paso: algo.", lista)
    assert t.index("• *A*") < t.index("De paso")
    t = poner_lista("Aquí tienes:\n• *A* — Pasillo X\n• *B* — Pasillo Y\n\nDe paso: algo.", lista)
    assert t.count("*A*") == 1 and t.count("*B*") == 1      # el modelo escribió la lista: no sale doble


def test_promo_sin_mayusculas_sostenidas():
    from any.nucleo.promociones import suavizar
    t = suavizar("POR CADA $100.000 en marcas o $300.000 acumulados en JUMBO reciba 1 NÚMERO", ["Jumbo"])
    assert t.startswith("Por cada") and "Jumbo" in t and "número" in t


def test_torre_solo_salud_cuando_buscan_doctor():
    from any.flujos.torre_medica import busca_salud, es_de_salud

    class L:
        def __init__(self, n, d):
            self.nombre, self.descripcion, self.productos, self.rubro = n, d, [], ""
    assert busca_salud("hay un doctor cerca de Mercagan?")
    assert es_de_salud(L("FOSCAL", "Citología / Vacunación / Atención por enfermería"))
    assert not es_de_salud(L("Benitez Abogados", "Abogados | Torre Médica y Empresarial"))


def test_eventos_fin_de_semana_lo_calcula_el_codigo():
    from datetime import date
    from any.flujos.eventos import ficha_evento

    class E:
        name, time, location, description = "x", "", "", ""
    e = E(); e.date = "31/10/2026"
    assert ficha_evento(e, date(2026, 10, 20))["es_este_fin_de_semana"] is False
    e.date = "23/10/2026 al 25/10/2026"
    assert ficha_evento(e, date(2026, 10, 20))["es_este_fin_de_semana"] is True


# ── Entrada de Meta ───────────────────────────────────────────────

def test_entrada_lote_completo():
    from any.entrada import _firma_valida, extraer_mensajes
    lote = {"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "573001", "profile": {"name": "Ana"}}],
        "messages": [{"from": "573001", "id": "a", "type": "text", "text": {"body": "hola"}},
                     {"from": "573001", "id": "b", "type": "image", "image": {"id": "m1", "caption": "así"}},
                     {"from": "573001", "id": "c", "type": "interactive",
                      "interactive": {"button_reply": {"title": "Sí"}}}]}}]}]}
    ms = extraer_mensajes(lote)
    assert [m["message_id"] for m in ms] == ["a", "b", "c"] and ms[0]["nombre"] == "Ana"
    assert ms[1]["media_id"] == "m1" and ms[2]["texto"] == "Sí"
    import hashlib, hmac  # noqa: E401
    os.environ["META_APP_SECRET"] = "s"
    firma = "sha256=" + hmac.new(b"s", b"{}", hashlib.sha256).hexdigest()
    assert _firma_valida(b"{}", firma) and not _firma_valida(b"{}", "sha256=mala")
    os.environ["META_APP_SECRET"] = ""


# ── Recorrido completo (núcleo con modelo simulado) ───────────────

def test_recorrido_privacidad_y_traza():
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    db = _db()
    tel = "prueba-unidad"
    borrar_datos(db, tel)
    r1 = _correr(procesar(db, tel, "Ana", "hola"))
    assert len(r1.mensajes()) == 2 and "Ley 1581" in r1.mensajes()[0]      # aviso + respuesta
    r2 = _correr(procesar(db, tel, "Ana", "hay wifi?"))
    assert len(r2.mensajes()) == 1 and r2.flujo == "servicios_mall"         # el aviso no se repite
    assert r2.meta["traza_id"]
    r3 = _correr(procesar(db, tel, "Ana", "me robaron la billetera"))
    assert r3.flujo == "emergencia_queja" and "barichara" in r3.texto.lower()
    _correr(procesar(db, tel, "Ana", "eliminar mis datos"))
    r5 = _correr(procesar(db, tel, "Ana", "sí, eliminar"))
    assert "eliminados" in r5.texto and r5.meta["borrado"].get("conversations")
    from models.conversation import Conversation
    assert db.query(Conversation).filter(Conversation.phone_number == tel).count() == 0


def test_recorrido_pausa_humana():
    from datetime import datetime, timedelta, timezone
    from models.conversation_flag import ConversationFlag
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    db = _db()
    tel = "prueba-pausa"
    borrar_datos(db, tel)
    db.merge(ConversationFlag(phone_number=tel, needs_human=True,
                              bot_paused_until=datetime.now(timezone.utc) + timedelta(minutes=30)))
    db.commit()
    r = _correr(procesar(db, tel, "Ana", "hola?"))
    assert not r.responder and not r.mensajes()
    borrar_datos(db, tel)


def test_recorrido_ubicacion_con_pin():
    from any.llm import simulado
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    from any.llm.base import LLMRespuesta
    db = _db()
    tel = "prueba-pin"
    borrar_datos(db, tel)
    simulado.MANEJADOR = lambda m, h, j: LLMRespuesta(
        texto=json.dumps({"flujo": "servicios_mall", "entidades": {"servicio": "ubicación"},
                          "consulta_reescrita": "dirección del centro comercial"}) if j else "Te dejo la ubicación 📍",
        modelo="simulado:x")
    try:
        r = _correr(procesar(db, tel, "Ana", "cómo llego al centro comercial"))
    finally:
        simulado.MANEJADOR = None
    assert any(a.tipo == "ubicacion" for a in r.adjuntos)
    borrar_datos(db, tel)


def test_recorrido_modelo_caido():
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    db = _db()
    tel = "prueba-caido"
    borrar_datos(db, tel)
    os.environ["ANY_LLM_ROUTER"] = os.environ["ANY_LLM_FLUJOS"] = "groq:modelo-sin-clave"
    os.environ["GROQ_API_KEY"] = ""
    try:
        r = _correr(procesar(db, tel, "Ana", "hola"))
        e = _correr(procesar(db, tel, "Ana", "hay un incendio"))
    finally:
        os.environ["ANY_LLM_ROUTER"] = os.environ["ANY_LLM_FLUJOS"] = "simulado:x"
    assert r.texto.startswith("¡Hola, Ana!")                                         # saludo de respaldo, nunca vacío
    assert "317 432 0138" in e.texto and "Barichara" in e.texto                     # emergencia sin IA
    borrar_datos(db, tel)


# ── Flujo locales ─────────────────────────────────────────────────

def test_locales_que_pide():
    from any.flujos.locales import que_pide
    assert que_pide(None, "Me regalas el número de Jarris") == "telefono"
    assert que_pide(None, "La carta de Mercagan por fa") == "carta"
    assert que_pide(None, "Tienes el instagram de Chevignon?") == "instagram"
    assert que_pide("horario", "y a qué hora?") == "horario"


def test_locales_seleccion_sin_ruido():
    from any.conocimiento.buscador import buscar_locales, seleccionar_relevantes, encontrar_local
    db = _db()
    ninos = [r.local.nombre for r in seleccionar_relevantes(buscar_locales(db, "almacen de ropa para niños"))]
    assert "Offcorss" in ninos and "Tomaticos" in ninos and "Americanino" not in ninos
    zapatos = [r.local.nombre for r in seleccionar_relevantes(buscar_locales(db, "dime todos los almacenes de zapatos"))]
    assert {"VILLA SHOES", "RIVANO", "RAMONA FLOWERS"} <= set(zapatos)     # 26/11: Tennis ya no vende calzado
    assert seleccionar_relevantes(buscar_locales(db, "Q supermercados hay"))[0].local.nombre == "Jumbo"
    assert encontrar_local(db, "la barra").nombre == "La Barra 1516"
    assert encontrar_local(db, "12b").nombre == "12B Burger Angus"


def test_locales_lista_la_pone_el_codigo():
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar

    def m(msgs, h, j):
        u = msgs[-1]["content"]
        if j and "MENSAJE:" in u:
            return LLMRespuesta(texto=json.dumps({"flujo": "locales", "entidades": {"categoria": "helado"}}),
                                modelo="simulado:x")
        if j:   # el juez intenta colar un local que no está en los candidatos: se ignora
            return LLMRespuesta(texto=json.dumps({"incluir": ["popsy", "Badelei", "Heladería Inventada"]}),
                                modelo="simulado:x")
        return LLMRespuesta(texto="¡Claro! Estos venden helado:\n{LISTA}\n¿Te paso la carta de alguno?",
                            modelo="simulado:x")
    db = _db()
    borrar_datos(db, "prueba-helado")
    simulado.MANEJADOR = m
    try:
        r = _correr(procesar(db, "prueba-helado", "Ana", "dónde venden helado"))
    finally:
        simulado.MANEJADOR = None
    t = r.texto
    assert "{LISTA}" not in t and "Inventada" not in t
    assert t.index("*DOTOS*") < t.index("*POPSY*") and "*BADELEI*" not in t     # alfabético; Badelei no vende helado
    assert "wa.me/57" in t and "¿Te paso la carta de alguno?" in t   # al final puede ir la novedad del día
    borrar_datos(db, "prueba-helado")


def test_pendiente_no_usa_ia():
    """Un tema sin especialista (si se agrega uno nuevo al router antes de construirlo) responde sin IA."""
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.harness import FlujoPendiente
    llamadas = []
    simulado.MANEJADOR = lambda m, h, j: (llamadas.append(j), LLMRespuesta(texto="Estilo & Corte", modelo="s"))[1]

    class C:
        pass
    c = C()
    c.decision, c.traza = None, type("T", (), {"paso": lambda *a: None, "alerta": lambda *a: None})()
    try:
        r = _correr(FlujoPendiente("tema_nuevo").ejecutar(c))
    finally:
        simulado.MANEJADOR = None
    assert llamadas == [] and "317 432 0138" in r.texto


def test_cine_tarifas_del_dia():
    from datetime import datetime
    from any.conocimiento import cine_datos as cd
    db = _db()
    if not cd.bloque(db, "tarifa"):
        return   # la base no tiene tarifas cargadas
    jueves = cd.tarifas_del_dia(db, datetime(2026, 10, 22, 18, 0))
    assert jueves and all(t["dia"] == "Jueves" for t in jueves)
    assert any(t["general"].startswith("$") for t in jueves)


def test_promo_regla_unica():
    from datetime import datetime, timedelta
    from any.config import ZONA_HORARIA
    from any.nucleo import promociones
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.tipos import Turno

    class C:  # contexto mínimo
        pass
    c = C()
    c.db, c.telefono, c.sesion_nueva = _db(), "prueba-promo", True
    c.ahora = datetime(2026, 10, 21, 15, 0, tzinfo=ZONA_HORARIA)
    c.historial = [Turno("user", "hola", c.ahora - timedelta(minutes=5))]
    borrar_datos(c.db, c.telefono)
    assert promociones.elegir(c, "emergencia_queja") is None and promociones.elegir(c, "eventos") is None
    vig = promociones.vigentes(c.db, c.ahora.date())
    if not vig:
        return   # la base no tiene nada vigente
    vistas = set()
    for _ in range(len(vig)):                      # rota: cada novedad vigente sale una vez antes de repetir
        p = promociones.elegir(c, "locales")
        assert p and (p["entity_type"], p["entity_id"]) not in vistas
        vistas.add((p["entity_type"], p["entity_id"]))
        texto, agregada = promociones.asegurar(c, p, "Te paso la lista.")
        assert agregada and p["datos"]["nombre"] in texto      # si la IA no la mencionó, va igual
        c.ahora += timedelta(minutes=1)
    assert promociones.elegir(c, "locales") is not None        # se acabaron: vuelve a empezar
    borrar_datos(c.db, c.telefono)


# ── Fase 4: domicilios, QR, foto ─────────────────────────────────

def _sim_domicilio(m, h, j):
    from any.llm.base import LLMRespuesta
    u = m[-1]["content"] if isinstance(m[-1]["content"], str) else ""
    if j and "MENSAJE:" in u:
        return LLMRespuesta(texto=json.dumps({"flujo": "domicilios", "entidades": {"local": "12B Burger Angus"}}),
                            modelo="simulado:x")
    if j and "MENSAJE DEL CLIENTE" in u:
        msg = u.split("MENSAJE DEL CLIENTE:", 1)[1].lower()
        datos = {"nombre": None, "celular": None, "direccion": None, "pedido": None, "pago": None}
        if "ana" in msg:
            datos.update(nombre="Ana", direccion="Calle 10 # 5-20, barrio Centro", pedido="2 hamburguesas sencillas",
                         pago="efectivo")
        return LLMRespuesta(texto=json.dumps(datos), modelo="simulado:x")
    return LLMRespuesta(texto="Con gusto te ayudo con eso.", modelo="simulado:x")


def test_domicilio_completo_con_confirmacion():
    from any.llm import simulado
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    from models.delivery_management import DeliveryManagement
    db = _db()
    tel = "573001234567"
    borrar_datos(db, tel)
    simulado.MANEJADOR = _sim_domicilio
    try:
        r1 = _correr(procesar(db, tel, "Ana", "quiero pedir un domicilio de 12b"))
        assert r1.flujo == "domicilios"
        r2 = _correr(procesar(db, tel, "Ana", "soy Ana, calle 10 # 5-20 barrio Centro, 2 hamburguesas, efectivo"))
        assert "¿Lo confirmas?" in r2.texto and "2 hamburguesas" in r2.texto and "300 123 4567" in r2.texto
        r3 = _correr(procesar(db, tel, "Ana", "sí"))
    finally:
        simulado.MANEJADOR = None
    assert "wa.me/573219181497?text=" in r3.texto
    g = db.query(DeliveryManagement).filter(DeliveryManagement.phone_number == tel).first()
    assert g and g.status == "completed" and g.payment_method == "Efectivo"
    borrar_datos(db, tel)


def test_domicilio_pago_y_celular_sin_ia():
    from any.flujos.domicilios import celular_en_texto, pago_en_texto
    assert pago_en_texto("una hamburguesa y pago por nequi") == "Transferencia"
    assert pago_en_texto("pago con Daviplata") == "Transferencia"
    assert pago_en_texto("en efectivo") == "Efectivo"
    assert pago_en_texto("contraentrega") == "Efectivo"
    assert pago_en_texto("calle 15 # 9-30") is None
    assert celular_en_texto("mi cel 300 111 2233, calle 15") == "300 111 2233"
    assert celular_en_texto("+57 3001112233") == "300 111 2233"
    assert celular_en_texto("calle 15 # 9-30") is None
    from any.flujos.domicilios import _no_es_pedido
    assert _no_es_pedido("domicilio de 12B Burger Angus", "12B Burger Angus")
    assert not _no_es_pedido("2 hamburguesas clásicas", "12B Burger Angus")


def test_router_mensaje_sin_palabras():
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.router import decidir
    from any.nucleo.trazas import Traza

    class E:
        flujo_activo, ultimo_flujo, ultimas_entidades = None, "servicios_mall", {}

    class C:
        pass
    simulado.MANEJADOR = lambda m, h, j: LLMRespuesta(texto=json.dumps({"flujo": "servicios_mall"}), modelo="simulado:x")
    try:
        for m in ["?", "...", "👍", "¿?"]:
            c = C()
            c.mensaje, c.historial, c.estado, c.traza = m, [], E(), Traza("x", "x", "prueba")
            c.imagen, c.db = None, _db()
            d = _correr(decidir(c))
            assert d.flujo == "conversacion", m
        c.mensaje = "¿y el horario?"
        assert _correr(decidir(c)).flujo == "servicios_mall"      # con palabras sí decide el router
    finally:
        simulado.MANEJADOR = None


def test_domicilio_cancelar_y_recordatorio():
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    db = _db()
    tel = "prueba-dom2"
    borrar_datos(db, tel)
    simulado.MANEJADOR = _sim_domicilio
    try:
        _correr(procesar(db, tel, "Ana", "quiero un domicilio de 12b"))
        simulado.MANEJADOR = lambda m, h, j: LLMRespuesta(
            texto=json.dumps({"flujo": "servicios_mall"}) if j else "Hay wifi gratis.", modelo="simulado:x")
        r = _correr(procesar(db, tel, "Ana", "hay wifi?"))
        assert "sigue abierto" in r.texto                                 # pregunta otra cosa: se le recuerda
        simulado.MANEJADOR = _sim_domicilio
        r = _correr(procesar(db, tel, "Ana", "cancelar"))
        assert r.flujo == "domicilios"
        r = _correr(procesar(db, tel, "Ana", "hay wifi?"))
    finally:
        simulado.MANEJADOR = None
    assert "sigue abierto" not in r.texto
    borrar_datos(db, tel)


def test_qr_estricto_y_escaneo():
    from models.zone import Zone
    from models.zone_scan import ZoneScan
    from any.flujos.navegacion_qr import codigo_qr
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar
    db = _db()
    if not db.query(Zone).filter(Zone.code == "T9").first():
        db.add(Zone(code="T9", floor="Nivel 1", description="Pasillo Vélez, frente a la fuente"))
        db.commit()
    try:
        assert codigo_qr(db, "Estoy en Zona T9") == "T9"
        assert codigo_qr(db, "dónde queda la zona de comidas") is None      # el sistema viejo leía "DE"
        assert codigo_qr(db, "estoy por la zona t9 cerca") == "T9"          # existe en la tabla
        tel = "prueba-qr"
        borrar_datos(db, tel)
        r = _correr(procesar(db, tel, "Ana", "Estoy en Zona T9"))
        assert r.flujo == "navegacion_qr"
        assert db.query(ZoneScan).filter(ZoneScan.phone_number == tel, ZoneScan.zone_code == "T9").count() == 1
        assert "nivel" not in r.texto.lower()
        borrar_datos(db, tel)
    finally:
        db.query(Zone).filter(Zone.code == "T9").delete()
        db.commit()


def test_imagen_usa_la_busqueda_de_locales():
    from any.llm import simulado
    from any.llm.base import LLMRespuesta
    from any.nucleo.guardias import borrar_datos
    from any.nucleo.harness import procesar

    def m(msgs, h, j):
        c = msgs[-1]["content"]
        if isinstance(c, list):   # la llamada de visión trae la foto
            return LLMRespuesta(texto=json.dumps({"es_producto": True, "que_es": "tenis deportivos",
                                                  "busqueda": "tenis", "color": "blanco"}), modelo="simulado:x")
        if j:
            return LLMRespuesta(texto='{"excluir": [], "agregar": []}', modelo="simulado:x")
        return LLMRespuesta(texto="Parecen unos tenis deportivos blancos. Estos locales venden algo así:\n{LISTA}",
                            modelo="simulado:x")
    db = _db()
    borrar_datos(db, "prueba-foto")
    simulado.MANEJADOR = m
    try:
        r = _correr(procesar(db, "prueba-foto", "Ana", "", imagen=b"\xff\xd8\xff\xe0 foto falsa"))
    finally:
        simulado.MANEJADOR = None
    assert r.flujo == "imagen" and "*TENNIS*" in r.texto and "{LISTA}" not in r.texto
    borrar_datos(db, "prueba-foto")


def test_ajustes_trazas_29_10():
    """Trazas del 29/10: «Háblame de claro», bancos, «Odonto Vital», saludo repetido."""
    import types
    from any.nucleo.router import local_por_nombre_exacto
    from any.conocimiento.texto import normalizar
    from any.nucleo.guardias import quitar_saludo_repetido
    from any.flujos.servicios_mall import entidades_financieras, _PIDE_FINANCIERO
    from any.flujos.locales import Locales
    from any.conocimiento.catalogo import locales
    db = _db()
    nombres = {l.nombre for l in locales(db)}
    c = lambda m: types.SimpleNamespace(mensaje=m, db=db)
    if "CLARO" in nombres:
        assert local_por_nombre_exacto(c("Háblame de claro")).nombre == "CLARO"
        assert local_por_nombre_exacto(c("info de la tienda claro")).nombre == "CLARO"
        assert local_por_nombre_exacto(c("“Háblame de claro")).nombre == "CLARO"       # copiado con comillas
    assert local_por_nombre_exacto(c("claro")) is None and local_por_nombre_exacto(c("claro que sí")) is None
    assert _PIDE_FINANCIERO.search("que bancos hay") and _PIDE_FINANCIERO.search("hay alguna sucursal bancaria")
    assert _PIDE_FINANCIERO.search("hay alguna sucursal de davivienda")
    if "Paga Facil" in nombres:
        assert "Paga Facil" in [e["nombre"] for e in entidades_financieras(db)]
    assert "Jottatravel" not in [e["nombre"] for e in entidades_financieras(db)]
    if "Orthonext" in nombres:
        assert "Orthonext" in [l.nombre for l in Locales._consultorios_parecidos(db, "Odonto vital")]
    assert Locales._consultorios_parecidos(db, "seguros") == []

    class _T:
        def alerta(self, *_): pass
    en_curso = types.SimpleNamespace(sesion_nueva=False, historial=[1], traza=_T())
    nueva = types.SimpleNamespace(sesion_nueva=True, historial=[], traza=_T())
    assert quitar_saludo_repetido(en_curso, "¡Hola, Edgar! En el centro comercial hay tres cajeros.") == \
        "En el centro comercial hay tres cajeros."
    assert quitar_saludo_repetido(nueva, "¡Hola, Edgar! En el centro comercial hay tres cajeros.").startswith("¡Hola")
    assert quitar_saludo_repetido(en_curso, "¡Claro, Edgar! Hay tres cajeros en el centro.").startswith("¡Claro")
    from any.flujos.eventos import _quitar_promesa_de_afiches as afi
    t = afi(en_curso, "• *Concurso*\n• *Misa*\n\nLos afiches de ambos eventos van adjuntos.\n\n¿Algo más?", 1)
    assert "afiche" not in t and "*Misa*" in t and "¿Algo más?" in t
    assert "afiche" not in afi(en_curso, "Es el 31/10.\n\n¿Quieres que te envíe el afiche? 🎉", 1)
    assert afi(en_curso, "Hay concurso el 31/10.", 1) == "Hay concurso el 31/10."


def test_nunca_niega_lo_que_existe():
    """30/10: «¿hay algún local que vende seguros?» → «no hay» (y Gopass vende SOAT, EPS Sura está en la Torre);
    «¿hay sucursal de Davivienda?» → «no» sin mencionar el cajero ni Paga Fácil; «la zona Entidades Financieras»."""
    import types
    from any.flujos.locales import Locales, palabras_clave, quitar_rubros_como_lugar
    from any.conocimiento.catalogo import locales
    db = _db()
    nombres = {l.nombre for l in locales(db)}

    class _T:
        def paso(self, *_): pass
        def alerta(self, *_): pass
        def llm(self, *_): pass
    L = Locales()

    async def juez(ctx, b, seg, pos):        # sin IA: el juez deja pasar todo lo que encontró el buscador
        return seg + pos
    L._juez = juez
    ctx = lambda m: types.SimpleNamespace(db=db, mensaje=m, traza=_T())
    d = _correr(L._red_de_seguridad(ctx("hay algun local que vende seguros?"), "seguros", None))
    if "Gopass" in nombres:
        assert d is not None and "Gopass" in d.meta["lista_equidad"]
    if "EPS Sura" in nombres:
        assert "EPS Sura" in d.meta["lista_equidad"]
    d = _correr(L._red_de_seguridad(ctx("¿Hay sucursal de Davivienda?"), "¿Hay sucursal de Davivienda?", None))
    if "Paga Facil" in nombres:
        assert d is not None and "Paga Facil" in [e["nombre"] for e in d.hechos["entidades_financieras_del_centro_comercial"]]
    assert _correr(L._red_de_seguridad(ctx("venden helicopteros?"), "helicopteros", None)) is None
    # seguros / SOAT van siempre a locales (el modelo mandaba «pagar el SOAT» a la Torre Médica)
    from any.nucleo.router import decidir
    from any.nucleo.estado import EstadoSesion as Estado
    for m in ("¿dónde puedo pagar el SOAT?", "hay algun local que vende seguros?"):
        cx = types.SimpleNamespace(db=db, mensaje=m, imagen=None, estado=Estado("prueba-seguros"), traza=_T(), historial=[])
        assert _correr(decidir(cx)).flujo == "locales", m
    # si el juez falla, una mención de pasada («sucursal física» en People Plays) no se toma como respuesta
    async def juez_falla(ctx, b, seg, pos):
        return None
    L._juez = juez_falla
    d = _correr(L._lista(ctx("¿hay sucursal de Davivienda?"), {"categoria": "banco"}, "¿hay sucursal de Davivienda?", None))
    assert d.hechos.get("modo") != "ficha"
    # «¿dónde pago el SOAT?»: Gopass dice «SOAT» en su descripción → entra seguro aunque el juez no lo agregue
    async def juez_tacanio(ctx, b, seg, pos):
        return seg
    L._juez = juez_tacanio
    if "Gopass" in nombres:
        d = _correr(L._lista(ctx("¿dónde puedo pagar el SOAT?"), {"categoria": "seguros"}, "¿dónde puedo pagar el SOAT?", None))
        assert "Gopass" in (d.meta.get("lista_equidad") or [d.hechos.get("local", {}).get("nombre")])
    c2 = types.SimpleNamespace(db=db, traza=_T())
    assert "financier" not in quitar_rubros_como_lugar(c2, "Hay cajeros.\n\nVe a la zona de *Entidades Financieras* y pregunta.").lower()
    assert "financier" not in quitar_rubros_como_lugar(c2, "Hay cajeros. Está dentro del área de servicios financieros del mall.").lower()
    assert quitar_rubros_como_lugar(c2, "Está en la Plazoleta de Comidas La Ceiba.") == "Está en la Plazoleta de Comidas La Ceiba."
    # 25/11: nombrar el rubro NO es usarlo como lugar (se borraba la respuesta de «¿qué venden en Mantra?»)
    frase = "En *MANTRA* encontrarás accesorios y bisutería: bolsos, termos y relojes."
    assert quitar_rubros_como_lugar(c2, frase) == frase
    # trazas 30/10 1:30 am: «haz el giro en los cajeros», «paga el SOAT en el cajero», «sin zona especificada»,
    # y una lista que abría con «No hay un punto para pagar el SOAT»
    from any.nucleo.guardias import quitar_afirmaciones_falsas
    from any.flujos.locales import no_negar_lo_que_hay
    t = quitar_afirmaciones_falsas(c2, "¡Mira! Para hacer un giro puedes usar los cajeros del Paseo de la Cruz.\n\n"
                                       "También el punto *Paga Fácil* hace envíos de dinero aunque no tiene zona especificada.")
    assert "cajero" not in t and "zona especificada" not in t and t.split("\n\n")[-1].startswith("El punto *Paga Fácil*")
    assert "cajeros" in quitar_afirmaciones_falsas(c2, "Hay 3 cajeros: Davivienda, Banco de Bogotá y Bancolombia.")
    t = no_negar_lo_que_hay(c2, "¡Mira! No hay un punto para el SOAT, pero ve a la Torre.\n\n• *GOPASS* — Zona Terrazas")
    assert "No hay" not in t and "*GOPASS*" in t
    assert "pago" not in palabras_clave("donde pago el soat") and "soat" in palabras_clave("donde pago el soat")
    c = types.SimpleNamespace(db=db, traza=_T())
    t = quitar_rubros_como_lugar(c, "No tenemos sucursal.\n\nSi buscas, tienes la zona *Entidades Financieras y Cajeros*, con bancos.\n\n¿Algo más?")
    if any((l.rubro or "") == "Entidades Financieras y Cajeros" for l in locales(db)):
        assert "Entidades Financieras" not in t and "¿Algo más?" in t



def test_servicio_que_en_realidad_es_un_local():
    """03/11: «¿Hay discoteca?» → el modelo lo mandó a servicios del mall y Any dijo que no había (y está IBIZA)."""
    import types
    from any.nucleo.router import _corregir_servicio_que_es_local
    from any.nucleo.tipos import Decision
    from any.conocimiento.catalogo import locales
    db = _db()

    class _T:
        def alerta(self, *_): pass
    ir = lambda m: _corregir_servicio_que_es_local(types.SimpleNamespace(db=db, mensaje=m, traza=_T()),
                                                   Decision("servicios_mall", {}, False, m, "x", "ia")).flujo
    if any(l.nombre == "Ibiza Social Club" for l in locales(db)):
        assert ir("¿Hay discoteca?") == "locales"
    for m in ("¿hay wifi?", "¿hay cajeros?", "¿hay baños?", "¿dónde queda el parqueadero?", "¿hay enfermería?",
              "¿dónde puedo dejar mi bicicleta?", "¿se puede entrar con mascota?"):
        assert ir(m) == "servicios_mall", m
    # 08/11: «¿Cuál es el horario del lavadero?» → dijo que no tenía el dato (está SPEED CLEAN CAR).
    # «horario» y «carro» solo acompañan: lo pedido es el lavadero.
    if any(l.nombre == "Speed Clean Car" for l in locales(db)):
        for m in ("Cuál es el horario del lavadero", "En el centro comercial puedo lavar mi carro",
                  "Hasta que horas hay lavadero de carros"):
            assert ir(m) == "locales", m
    # 06/11: «Y q información tienes de la casa del libro» fue a eventos y Any dijo que no existía.
    from any.nucleo.router import local_por_nombre_exacto
    from any.conocimiento.texto import normalizar
    if any(normalizar(l.nombre) == "casa del libro" for l in locales(db)):
        assert local_por_nombre_exacto(types.SimpleNamespace(db=db, mensaje="Y q información tienes de la casa del libro"))
    assert not local_por_nombre_exacto(types.SimpleNamespace(db=db, mensaje="que informacion tienes del parqueadero"))
    for m in ("¿a qué hora cierran?", "horario de atención al cliente", "horario del parqueadero",
              "horario de la plazoleta de comidas", "¿a qué hora abren los locales el domingo?"):
        assert ir(m) == "servicios_mall", m



def test_entidades_limpias_y_plan_de_internet():
    """11/11: categoría como lista («['ropa deportiva']») o como la pregunta entera; «Quiero plan de internet» se
    fue al wifi del mall y dijo que no sabía (CLARO vende planes de internet)."""
    import types
    from any.nucleo.router import _corregir_servicio_que_es_local, limpiar_entidades
    from any.nucleo.tipos import Decision
    assert limpiar_entidades({"categoria": ["ropa deportiva"]}) == {"categoria": "ropa deportiva"}
    assert limpiar_entidades({"categoria": ["gomitas", "caramelos"]}) == {"categoria": "gomitas y caramelos"}
    assert limpiar_entidades({"categoria": "¿Dónde puedo encontrar ropa?"}) == {}
    assert limpiar_entidades({"categoria": "['cobijas']"}) == {}
    assert limpiar_entidades({"local": ["Koaj"]}) == {"local": "Koaj"}
    db = _db()
    from any.conocimiento.catalogo import locales
    if any(l.nombre == "CLARO" for l in locales(db)):
        class _T:
            def alerta(self, *_): pass
        ir = lambda m: _corregir_servicio_que_es_local(types.SimpleNamespace(mensaje=m, db=db, traza=_T()),
                                                       Decision("servicios_mall", {"servicio": "wifi"}, False, m, "", "ia")).flujo
        assert ir("Quiero plan de internet") == "locales"
        assert ir("hay wifi?") == "servicios_mall"


def test_banco_busqueda_productos():
    """11/11: banco de preguntas REALES de producto/categoría con los locales que deben y no pueden salir
    (any/evals/banco_busqueda.py). Antes del cambio: 39 de 61 bien."""
    from any.evals.banco_busqueda import evaluar
    total, fallas = evaluar(_db())
    assert not fallas, f"{len(fallas)}/{total} fallan:\n" + "\n".join(fallas[:15])


def test_respuesta_no_inventa_locales_ni_cantidades():
    """11/11: «Quiero una manilla» → la IA agregó 4 locales que no estaban en los datos; «Gomitas» → «tienes 2
    locales» y no puso ninguno; «Tengo 5 opciones» con 6 en la lista."""
    import types
    from any.flujos.locales import Locales

    class _T:
        def alerta(self, *_): pass
        def paso(self, *_): pass
        def llm(self, *_): pass
    db = _db()
    L = Locales()
    ctx = types.SimpleNamespace(db=db, mensaje="Quiero una manilla", traza=_T(), decision=None,
                                estado=types.SimpleNamespace(ultimas_entidades={}))
    d = asyncio.run(L._reunir(ctx))
    texto = ("Aquí tienes los locales con manillas:\n• *KOAJ* — Pasillo Vélez\n• *STOP JEANS* — Pasillo Vélez\n"
             "Tengo *9* opciones.\nDe paso: *HAPPYLANDIA* 50% los lunes")
    out = L.componer(ctx, d, texto)
    assert "KOAJ" not in out and "STOP JEANS" not in out, out
    assert "HAPPYLANDIA" in out                      # la línea «De paso» no se toca
    n = len(d.meta.get("lista_equidad") or []) or 1
    assert f"*{n}*" in out, out
    assert "{LISTA}" not in L.componer(ctx, type(d)(hechos={"modo": "ficha", "local": {"nombre": "x"}}), "Hola {LISTA}")


def test_todos_los_locales_por_nombre_en_todas_las_formas():
    """10/11: «que no vuelva a fallar»: cada local se encuentra por su nombre escrito de muchas formas
    (con o sin tildes, en minúscula, solo o dentro de una pregunta)."""
    import unicodedata
    from any.flujos.locales import buscar_locales
    from any.conocimiento.catalogo import locales
    db = _db()
    sin_tilde = lambda t: "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    formas = ("{n}", "háblame de {n}", "horario de {n}", "teléfono de {n}", "dónde queda {n}", "{n} a qué hora abre",
              "info de {n}", "{n} tiene domicilio?")
    malas = []
    for l in locales(db):
        for n in {l.nombre, l.nombre.lower(), sin_tilde(l.nombre.lower())}:
            for f in formas:
                r = buscar_locales(db, f.format(n=n), incluir_torre=True)
                if not (r and r[0].local.nombre == l.nombre or any(x.local.nombre == l.nombre and x.nombre_exacto for x in r[:3])):
                    malas.append((l.nombre, f.format(n=n)))
    assert not malas, malas[:10]


def test_fruta_de_jugo_es_jugo():
    """10/11: «Quiero naranja» no encontraba nada."""
    import types
    from any.flujos.locales import Locales

    class _T:
        def alerta(self, *_): pass
        def paso(self, *_): pass
        def llm(self, *_): pass
    db = _db()
    for m in ("Quiero naranja", "una limonada", "jugo de naranja"):
        h = asyncio.run(Locales()._lista(types.SimpleNamespace(db=db, mensaje=m, traza=_T()), {}, m, None)).hechos
        assert h.get("modo") != "sin_resultados", m


def test_bandeja_no_pierde_mensajes():
    """10/11: Any «dejó de responder»: los mensajes que llegaron mientras el servidor se reiniciaba se perdían.
    Ahora quedan guardados y se responden al volver; si Meta reenvía uno, no se responde dos veces."""
    import json as _json
    from datetime import datetime, timedelta, timezone
    from models.database import create_tables, SessionLocal
    from models.mensaje_entrante import MensajeEntrante
    from services import bandeja
    create_tables()
    vistos = []

    async def _fake(msg):
        vistos.append(msg["message_text"])
    wamid = f"wamid.prueba.{datetime.now().timestamp()}"
    m = {"phone_number": "570000000099", "name": "Prueba", "message_id": wamid, "message_type": "text",
         "message_text": "Quiero naranja"}
    estado, mid = bandeja.guardar(m)
    assert estado == "nuevo" and mid
    assert bandeja.guardar(m)[0] == "repetido"
    db = SessionLocal()
    f = db.query(MensajeEntrante).filter_by(id=mid).first()
    f.estado, f.recibido = "procesando", datetime.now(timezone.utc) - timedelta(minutes=2)   # «se cayó a medias»
    db.commit(); db.close()
    bandeja.ARRANQUE = datetime.now(timezone.utc)
    asyncio.run(bandeja.revisar_una_vez(_fake))
    assert vistos == ["Quiero naranja"], vistos
    asyncio.run(bandeja.revisar_una_vez(_fake))
    assert vistos == ["Quiero naranja"], vistos          # no se repite
    db = SessionLocal(); db.query(MensajeEntrante).filter_by(id=mid).delete(); db.commit(); db.close()


def test_carta_de_seguimiento_la_de_la_barra():
    """09/11: «¿la de la barra?» después de pedir cartas: el modelo puso {"categoria": "carta"} y Any dijo que
    La Barra 1516 no tenía carta (sí la tiene)."""
    import types
    from any.flujos.locales import Locales, carta_de
    from any.conocimiento.catalogo import locales
    from any.nucleo.tipos import Decision
    db = _db()
    barra = next((l for l in locales(db) if l.nombre == "La Barra 1516"), None)
    if not barra or not any(carta_de(barra)):
        return

    class _T:
        def alerta(self, *_): pass
        def paso(self, *_): pass
        def llm(self, *_): pass
    ctx = types.SimpleNamespace(db=db, mensaje="la de la barra?", traza=_T(),
                                decision=Decision("locales", {"categoria": "carta"}, True, "¿Me puedes enviar la carta de la barra?", "x", "ia"),
                                estado=types.SimpleNamespace(ultimas_entidades={"local": "Mercagan"}))
    d = asyncio.run(Locales()._reunir(ctx))
    assert d.hechos.get("lo_que_pide") == "carta" and d.hechos["local"]["nombre"] == "La Barra 1516", d.hechos


def test_lavadero_solo_speed_clean_car():
    """08/11: «¿Cuál es el horario del lavadero?» listó Gopass (su app paga «autolavados») y King Helmets (lava
    cascos). Lavadero = lavar carros/motos: solo Speed Clean Car."""
    import types
    from any.flujos.locales import Locales
    from any.conocimiento.catalogo import locales
    db = _db()
    if not any(l.nombre == "Speed Clean Car" for l in locales(db)):
        return

    class _T:
        def alerta(self, *_): pass
        def paso(self, *_): pass
        def llm(self, *_): pass
    for m in ("Cuál es el horario del lavadero?", "En el centro comercial puedo lavar mi carro",
              "Hasta que horas hay lavadero de carros", "hay car wash"):
        d = asyncio.run(Locales()._lista(types.SimpleNamespace(db=db, mensaje=m, traza=_T()), {}, m, None))
        nombres = [x["nombre"] for x in d.hechos.get("locales_para_tu_contexto", [])] or [(d.hechos.get("local") or {}).get("nombre")]
        assert nombres == ["Speed Clean Car"], (m, nombres)


def test_ajustes_05_11():
    """05/11: la gerente no da su número; correos solo @elpuente.com.co; Instagram solo perfiles;
    «años en el mercado» no hace supermercado a un colchón."""
    import types
    from any.conocimiento.areas import areas, ficha_area, area_para
    from any.nucleo.guardias import quitar_numeros_privados
    from any.flujos.locales import instagram_de
    g = ficha_area(area_para("quiero hablar con la gerente"))
    assert "telefono" not in g and "whatsapp" not in g and "como_contactar" in g
    assert all("ccelpuente" not in str(a) for a in areas())

    class _T:
        def alerta(self, *_): pass
    t = quitar_numeros_privados(types.SimpleNamespace(traza=_T()), "La gerente es Delis.\nTeléfono: 316 619 4089\nCorreo: gerencia@elpuente.com.co")
    assert "4089" not in t and "gerencia@" in t
    loc = lambda link, desc="": types.SimpleNamespace(carta_link=link, descripcion=desc)
    assert instagram_de(loc("https://www.instagram.com/reels/DJ-bjyXsJlF/")) is None
    assert instagram_de(loc("", "x | Instagram: https://www.instagram.com/popular/tienda-jumbo-san-gil/")) is None
    assert instagram_de(loc("https://www.instagram.com/reel/abc/", "Instagram: https://www.instagram.com/oxfordjeans/")) == \
        "https://www.instagram.com/oxfordjeans/"



def test_nombre_parecido():
    """05/11: «¿en qué pasillo está Polito?» listaba 33 locales; es POLOLOS."""
    from any.flujos.locales import Locales
    from any.conocimiento.catalogo import locales
    db = _db()
    nombres = {l.nombre for l in locales(db)}
    if "Pololos" in nombres:
        assert Locales._nombre_parecido(db, "Polito").nombre == "Pololos"
    for n in ("Odonto Vital", "Davivienda", "Helicopteros", "Pizza"):
        assert Locales._nombre_parecido(db, n) is None, n


def test_cartelera_se_actualiza_sin_perder_posters():
    """14/11: la cartelera de Cinelandia debe quedar SIEMPRE al día: lo que ya no está se borra (con su foto),
    lo que sigue conserva su id y su póster del panel, y lo nuevo trae el póster de la web."""
    from datetime import datetime, timedelta
    from any.config import ZONA_HORARIA
    from any.conocimiento import cine_datos as cd
    from models.cine_funcion import CineFuncion
    from models.entity_photo import EntityPhoto
    from services.sincronizador import _guardar_cartelera, leer_cartelera
    html = ('<div><a href="pelicula.php?id=7&fecha=20261115"><img alt="Póster de ZOOTOPIA 2" '
            'src="/imagenes/peliculas/zoo.jpg"></a><a href="pelicula.php?id=7&fecha=20261115">ZOOTOPIA 2</a>'
            '<span>FORMATO: 2D GENERO: Animación DURACIÓN: 100 MIN</span>'
            '<a href="pelicula.php?id=7&fecha=20261115">3:00 PM</a></div>')
    cart = leer_cartelera(html)
    assert cart["hoy"][0]["title"] == "ZOOTOPIA 2" and cart["hoy"][0]["poster"].endswith("/imagenes/peliculas/zoo.jpg")
    assert cart["hoy"][0]["poster"].startswith("https://www.cinelandia.com.co/")
    db = _db()
    cine = cd.local_cine(db)
    if not cine:
        return
    try:
        db.query(CineFuncion).filter(CineFuncion.store_id == cine.id).delete()
        db.query(EntityPhoto).filter(EntityPhoto.entity_type == "cine_funcion").delete()
        vieja, sigue = CineFuncion(store_id=cine.id, title="Película vieja"), CineFuncion(store_id=cine.id, title="Zootopia 2")
        db.add_all([vieja, sigue])
        db.flush()
        db.add(EntityPhoto(entity_type="cine_funcion", entity_id=sigue.id, photo_url="https://panel/zoo.png", label="poster"))
        db.add(EntityPhoto(entity_type="cine_funcion", entity_id=vieja.id, photo_url="https://panel/vieja.png", label="poster"))
        db.flush()
        id_sigue, id_vieja = sigue.id, vieja.id
        cart["hoy"].append({**cart["hoy"][0], "id": "8", "title": "ESTRENO NUEVO", "poster": "https://www.cinelandia.com.co/n.jpg"})
        r = _guardar_cartelera(db, cine.id, cart, [{}, {}])
        assert r == {"nuevas": 1, "quitadas": 1, "posters_nuevos": 1}, r
        titulos = {f.title: f for f in db.query(CineFuncion).filter(CineFuncion.store_id == cine.id)}
        assert set(titulos) == {"ZOOTOPIA 2", "ESTRENO NUEVO"} and titulos["ZOOTOPIA 2"].id == id_sigue
        assert titulos["ZOOTOPIA 2"].showtimes == "3:00 PM"
        fotos = lambda i: [x.photo_url for x in db.query(EntityPhoto).filter(EntityPhoto.entity_type == "cine_funcion",
                                                                              EntityPhoto.entity_id == i)]
        assert fotos(id_sigue) == ["https://panel/zoo.png"] and fotos(id_vieja) == []
        assert fotos(titulos["ESTRENO NUEVO"].id) == ["https://www.cinelandia.com.co/n.jpg"]
        ahora = datetime.now(ZONA_HORARIA)
        assert cd.frescura(db, ahora) is not None
        assert (cd.frescura(db, ahora + timedelta(days=9)) or 0) >= 8
    finally:
        db.rollback()


def test_cartelera_por_fecha_y_formato():
    """01/12: «El Gato con Sombrero – 2:35, 2:30, 4:35» (la web trae horarios de varios días y se mezclaban) y
    «Hechizo» 3D de las 6:40 p. m. desaparecía (2D y 3D son dos fichas con el mismo título y la segunda se botaba)."""
    from any.conocimiento import cine_datos as cd
    from models.cine_funcion import CineFuncion
    from services.sincronizador import _guardar_cartelera, leer_cartelera

    def ficha(pid, titulo, fmt, horas):
        return (f'<div><a href="pelicula.php?id={pid}&fecha=20261201"><img alt="Póster de {titulo}" src="/p{pid}.jpg"></a>'
                f'<a href="pelicula.php?id={pid}&fecha=20261201">{titulo}</a><span>FORMATO: {fmt} GENERO: X</span>'
                + "".join(f'<a href="pelicula.php?id={pid}&fecha={f}">{h}</a>' for f, h in horas) + '</div>')
    html = (ficha(1, "EL GATO CON SOMBRERO", "2D", [("20261201", "2:35 PM"), ("20261202", "2:30 PM"),
                                                       ("20261202", "4:35 PM")])
            + ficha(2, "HECHIZO: BIENVENIDOS A HEXE", "2D", [("20261201", "8:45 PM"), ("20261201", "2:30 PM"),
                                                               ("20261201", "4:35 PM")])
            + ficha(3, "HECHIZO: BIENVENIDOS A HEXE", "3D", [("20261201", "6:40 PM")]))
    cart = leer_cartelera(html)
    h = {(p["title"], p["formato"][:2]): p["horarios"] for p in cart["hoy"]}
    assert h[("EL GATO CON SOMBRERO", "2D")] == ["2:35 PM"], h
    assert h[("HECHIZO: BIENVENIDOS A HEXE", "2D")] == ["2:30 PM", "4:35 PM", "8:45 PM"], h
    db = _db()
    cine = cd.local_cine(db)
    if not cine:
        return
    try:
        db.query(CineFuncion).filter(CineFuncion.store_id == cine.id).delete()
        _guardar_cartelera(db, cine.id, cart, [{}] * len(cart["hoy"]))
        t = {f.title: f.showtimes for f in db.query(CineFuncion).filter(CineFuncion.store_id == cine.id)}
        assert t["HECHIZO: BIENVENIDOS A HEXE"] == "2D: 2:30 PM, 4:35 PM, 8:45 PM; 3D: 6:40 PM", t
        assert t["EL GATO CON SOMBRERO"] == "2:35 PM", t
        # un registro viejo repetido (con horas de otro día) se borra en la siguiente sincronización
        db.add(CineFuncion(store_id=cine.id, title="EL GATO CON SOMBRERO", showtimes="2:30 PM, 4:35 PM"))
        db.flush()
        assert [f.showtimes for f in cd.cartelera(db) if f.title == "EL GATO CON SOMBRERO"] == ["2:30 PM, 4:35 PM"]
        _guardar_cartelera(db, cine.id, cart, [{}] * len(cart["hoy"]))
        assert [f.showtimes for f in db.query(CineFuncion).filter(CineFuncion.title == "EL GATO CON SOMBRERO")] \
            == ["2:35 PM"]
    finally:
        db.rollback()


def test_cine_horarios_los_revisa_el_codigo():
    """01/12: la IA dejó fuera la función 3D de Hechizo y pegó horas de otra película al Gato con Sombrero."""
    from any.flujos.cine import horarios_exactos
    cart = [{"titulo": "EL GATO CON SOMBRERO", "funciones": "2:35 PM"},
            {"titulo": "HECHIZO: BIENVENIDOS A HEXE", "estreno": True, "funciones": "2D: 2:30 PM, 8:45 PM; 3D: 6:40 PM"},
            {"titulo": "EBENEZER", "funciones": "6:45 PM, 9:00 PM"}]
    t = ("Cartelera de hoy:\n\n• *HECHIZO: BIENVENIDOS A HEXE* *(estreno)* – 2:30 PM, 8:45 PM\n"
         "• *EL GATO CON SOMBRERO* – 2:35 PM, 2:30 PM, 4:35 PM\n\n¿Te ayudo con algo más?")
    out = horarios_exactos(t, cart)
    assert "3D: 6:40 PM" in out and "• *EL GATO CON SOMBRERO* – 2:35 PM\n" in out and "EBENEZER" in out, out
    assert out.endswith("¿Te ayudo con algo más?")
    uno = "Hechizo: Bienvenidos a Hexe tiene funciones hoy."
    assert horarios_exactos(uno, cart) == uno


def test_cine_5_estrellas_es_del_mall():
    """02/12: «Cine 5 estrellas» / «cine bajo las estrellas» es una actividad gratis del centro comercial en el
    Teatrino (dentro de la programación del mes), no la cartelera de Cinelandia."""
    from types import SimpleNamespace as N
    from any.conocimiento.texto import normalizar
    from any3.cerebro import _cine_del_mall, es_cine_del_mall
    for m in ("¿Qué es el cine 5 estrellas?", "cine bajo las estrellas", "¿qué película dan en el teatrino?",
              "¿hay cine gratis el sábado?", "película navideña gratis"):
        assert es_cine_del_mall(normalizar(m)), m
    for m in ("¿qué películas hay en cine?", "cartelera de hoy", "¿Cinelandia tiene películas navideñas?",
              "boletas para cine gratis"):
        assert not es_cine_del_mall(normalizar(m)), m
    prog = N(name="Programación de diciembre en El Puente", description="• Sáb 05/12 — Cine 5 Estrellas: Teatrino.")
    d = N(eventos={"E1": N(name="Feria Navideña", description="x"), "E2": prog})
    alertas = []
    e = N(accion="cine", ids_eventos=[])
    _cine_del_mall(N(mensaje="¿Qué es el cine 5 estrellas?", traza=N(alerta=alertas.append)), d, e, normalizar)
    assert (e.accion, e.ids_eventos) == ("eventos", ["E2"]) and alertas
    e = N(accion="cine", ids_eventos=[])
    _cine_del_mall(N(mensaje="cartelera de hoy", traza=N(alerta=alertas.append)), d, e, normalizar)
    assert e.accion == "cine"


def test_trazas_del_10_12():
    """10/12: nombres propios, Tennis, «no hay» con locales nombrados, el Teatrino «en el **», «De Pasillo JUMBO»,
    títulos vacíos en la cartelera, indicaciones inventadas para llegar al baño, sábados que ya pasaron."""
    from datetime import date
    from types import SimpleNamespace as N
    from any.conocimiento.texto import normalizar
    from any.flujos.eventos import actividades
    from any.nucleo import guardias
    from any3.cerebro import _no_hay_pero_nombra_locales, _tennis_es_la_tienda
    # nombres propios
    t = guardias.nombres_propios("el centro comercial el puente queda cerca; en el puente hay nike. Toma el puente "
                                 "peatonal. puntodeinformacion@elpuente.com.co https://elpuente.com.co")
    assert "Centro Comercial El Puente" in t and "En El Puente hay Nike" in t.replace("en El", "En El"), t
    assert "el puente peatonal" in t and "puntodeinformacion@elpuente.com.co" in t and "https://elpuente.com.co" in t
    assert guardias.nombre_propio("people plays") == "People Plays"
    assert guardias.nombre_propio("CASA DEL LIBRO") == "Casa del Libro"
    assert guardias.nombre_propio("D'ITALY tennis") == "D'Italy Tennis"
    assert guardias.nombre_propio("Fuera de Serie (FDS)") == "Fuera de Serie (FDS)"
    assert guardias.nombre_propio("FootPrints") == "FootPrints"
    # Tennis con doble n es la tienda (si no habla de zapatos)
    d = N(locales={"L739": N(nombre="Tennis"), "L791": N(nombre="D'ITALY tennis"), "L701": N(nombre="FootPrints"),
                   "L783": N(nombre="Alucinada"), "L802": N(nombre="Punto de Información")})
    alertas = []
    tr = N(alerta=alertas.append)
    for m in ("y tennis", "para comprar en tennis", "quiero algo de tennis"):
        e = N(accion="locales", ids=["L791", "L701"], es_local_concreto=False, tambien=["L783"], tambien_producto="x")
        _tennis_es_la_tienda(N(mensaje=m, traza=tr), d, e, normalizar)
        assert (e.accion, e.ids, e.tambien) == ("locales", ["L739"], []), m
    for m in ("quiero unos tennis nike", "dónde queda d'italy tennis", "busco tenis"):
        e = N(accion="locales", ids=["L791", "L701"], es_local_concreto=False, tambien=[], tambien_producto="")
        _tennis_es_la_tienda(N(mensaje=m, traza=tr), d, e, normalizar)
        assert e.ids == ["L791", "L701"], m
    # «no hay» pero nombra locales que existen
    e = N(accion="no_hay", ids=[], es_local_concreto=False, pide="general")
    _no_hay_pero_nombra_locales(N(mensaje="a cuantos pasillos del punto de informacion queda alucinada", traza=tr), d, e,
                                normalizar)
    assert e.accion == "locales" and set(e.ids) == {"L783", "L802"} and e.pide == "ubicacion"
    # «De paso:» no es «Pasillo» mal copiado; un título sin contenido se quita
    ctx = N(traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": {"zona": "Pasillo Jumbo"}}}],
                    alerta=alertas.append))
    assert guardias._corregir_nombres(ctx, "De paso: Jumbo – Sábado de Asados") == "De paso: Jumbo – Sábado de Asados"
    t = guardias._sin_titulos_vacios("Cartelera:\n• A – 2:30 PM\n\n*Boletas (tarifas de hoy)*\n\n*Confitería* en la "
                                     "confitería tienes:\n\n*Promoción vigente*\nLunes a miércoles 2x1.")
    assert "Boletas" not in t and "tienes:" not in t and "Promoción vigente" in t and "• A" in t, t
    # indicaciones para llegar que no están en los datos
    ctx = N(traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": {"x": "Zonas sanitarias distribuidas. La "
                    "enfermería está ubicada en el lobby de la Torre Empresarial"}}}], alerta=alertas.append))
    t = guardias.quitar_indicaciones_inventadas(ctx, "servicios_mall", (
        "¡Claro! Los baños están repartidos por todo el centro comercial, y cerca de la Torre encontrarás uno en el "
        "mismo pasillo de llegada.\n\nSi vas por el lobby, al girar a la derecha verás la señal a pocos metros.\n\n"
        "¿Te ayudo con algo más?"))
    assert "derecha" not in t and "mismo pasillo" not in t and "repartidos por todo el centro comercial." in t, t
    assert guardias.quitar_indicaciones_inventadas(ctx, "locales", "Está justo al lado de Koaj.") == \
        "Está justo al lado de Koaj."
    # el piso que sí dicen los datos del turno se deja («el Teatrino, segundo piso del centro comercial»)
    datos = {"evento": {"actividades_que_faltan": ["Sáb 12/12 — Cine 5 Estrellas: en el Teatrino (segundo piso del "
                                                   "centro comercial)."]}}
    ctx = N(traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": datos}}], alerta=alertas.append),
            db=None, mensaje="", historial=[], sesion_nueva=True)
    r = guardias.revisar_salida(ctx, N(texto="¡Claro! El *Teatrino* está en el *segundo piso* del Centro Comercial "
                                             "El Puente.", flujo="eventos", meta={}, adjuntos=[]))
    assert "segundo piso" in r.texto and "**" not in r.texto, r.texto
    # los sábados que ya pasaron no se dicen; «hasta el…» no es «HOY»
    ev = N(name="Programación de diciembre en El Puente", date="01/12/2026 al 31/12/2026", description=(
        "x:\n• Sáb 05/12, 12/12, 19/12 y 26/12, 6:00 p. m. — Cine 5 Estrellas: en el Teatrino.\n"
        "• Hasta el 31/01/2027 — El Latido Millonario: Gane $13.000.000."))
    a = actividades(ev, date(2026, 12, 9))
    assert a[0]["corta"].startswith("Sáb 12/12, 19/12 y 26/12") and "05/12" not in a[0]["actividad"], a[0]
    assert a[1]["estado"] == "vigente"


def test_trazas_del_16_12():
    """16/12: «el único restaurante que tiene perros calientes es HAMBURGO» (Mero Merito dice «Hot Dog»); el pasillo
    Pinchote salió con 4 locales de 9; «carta cargada en nuestro sistema»; link markdown; zona inventada."""
    from types import SimpleNamespace as N
    from any.conocimiento.buscador import conceptos
    from any.conocimiento.no_encontrado import suavizar
    from any.conocimiento.texto import normalizar
    from any.nucleo import guardias
    from any3.cerebro import _pasillo_completo
    assert any("hot dog" in (c.frases or []) or "hot" in c.palabra for c in conceptos("perros calientes")) or \
        any(c.palabra.startswith("perro") for c in conceptos("hot dog"))
    al = []
    ctx = N(mensaje="", traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": {"x": "perros calientes"}}}],
                                alerta=al.append))
    t = guardias.quitar_exclusividad(ctx, "¡Claro! En El Puente el único restaurante que tiene perros calientes es:")
    assert "único" not in t and "un restaurante que tiene perros calientes" in t, t
    assert guardias.quitar_exclusividad(ctx, "Solo en *HAMBURGO* hay.") == "En *HAMBURGO* hay."
    ctx2 = N(traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": {"x": "es el único punto de "
                                                                                "distribución en Santander"}}}],
                     alerta=al.append))
    assert "único" in guardias.quitar_exclusividad(ctx2, "Es el único punto de distribución en Santander.")
    assert suavizar("12B no tiene la carta cargada en nuestro sistema.") == "12B no tiene la carta disponible por aquí."
    assert guardias.sin_links_markdown("📞 – [WhatsApp](https://wa.me/57314)") == "📞 – WhatsApp: https://wa.me/57314"
    ctx3 = N(mensaje="donde queda el teatrino", traza=N(pasos=[{"paso": "datos_reunidos", "detalle": {"hechos": {
        "x": "Teatrino (segundo piso del centro comercial)"}}}], alerta=al.append))
    t = guardias.quitar_zonas_inventadas(ctx3, "eventos", "El *Teatrino* está en el segundo piso, dentro de la zona "
                                                          "*Plaza Principal*.")
    assert "Plaza Principal" not in t and t.endswith("segundo piso."), t
    # los locales de un pasillo los arma el código (todos)
    d = N(locales={"L1": N(nombre="Dotos", zona="Pasillo Pinchote", es_torre=False),
                   "L2": N(nombre="OXFORD", zona="Pasillo Pinchote", es_torre=False),
                   "L3": N(nombre="Jumbo", zona="Pasillo Jumbo", es_torre=False),
                   "L4": N(nombre="Clínica", zona="Pasillo Pinchote", es_torre=True)})
    e = N(accion="locales", ids=["L1"], es_local_concreto=False, tambien=[], certeza="probable")
    _pasillo_completo(N(mensaje="que locales quedan en el pasillo pinchote?", traza=N(alerta=al.append)), d, e,
                      normalizar)
    assert e.ids == ["L1", "L2"] and e.certeza == "alta"
    e = N(accion="locales", ids=["L3"], es_local_concreto=False, tambien=[], certeza="alta")
    _pasillo_completo(N(mensaje="qué hay en jumbo", traza=N(alerta=al.append)), d, e, normalizar)
    assert e.ids == ["L3"]


def test_base_del_18_12():
    """18/12, base devuelta por el centro comercial: «Zona Terrazas» no existe, se llama «Segundo Piso» (y HAMBURGO
    queda en la «Plazoleta Dunas»); el número de Mercagan es solo para llamadas: nada de link de WhatsApp."""
    from types import SimpleNamespace as N
    from any.conocimiento import catalogo
    from any.conocimiento.catalogo import SOLO_LLAMADAS, ZONAS_OFICIALES, Local
    from any.conocimiento.texto import normalizar
    from any.nucleo import guardias
    from any3.cerebro import _pasillo_completo
    assert "Segundo Piso" in ZONAS_OFICIALES and "Plazoleta Dunas" in ZONAS_OFICIALES
    assert "Zona Terrazas" not in ZONAS_OFICIALES + guardias.ZONAS
    assert SOLO_LLAMADAS.search("El número 318 991 1535 es solo para llamadas: no reciben WhatsApp.")
    assert SOLO_LLAMADAS.search("No reciben whastp, solo llamadas")
    assert not SOLO_LLAMADAS.search("Pedidos por WhatsApp o llamadas al 318")
    loc = Local(id=1, nombre="Mercagan", numero="", zona="Plazoleta de Comidas La Ceiba", rubro="Restaurante",
                productos=[], descripcion="", horario="", telefono="3189911535", whatsapp=None, carta_link=None,
                categoria="", es_torre=False, es_servicio=False, es_cine=False, solo_llamadas=True)
    f = loc.ficha()
    assert loc.fijo == "318 991 1535" and "whatsapp" not in f and "solo para llamadas" in f["solo_telefono_fijo"], f
    al = []
    original = catalogo.locales
    catalogo.locales = lambda db: [loc]
    try:
        ctx = N(db=None, traza=N(alerta=al.append))
        t = guardias.sin_whatsapp_de_solo_llamadas(ctx, "*MERCAGAN* 👉 WhatsApp: https://wa.me/573189911535")
        assert t == "*MERCAGAN* 👉 318 991 1535 (solo llamadas)", t
        assert guardias.sin_whatsapp_de_solo_llamadas(ctx, "👉 https://wa.me/573001112233") == "👉 https://wa.me/573001112233"
    finally:
        catalogo.locales = original
    # «¿qué hay en el segundo piso?» son los locales de la zona «Segundo Piso», aunque el cerebro pida aclarar
    d = N(locales={"L1": N(nombre="Cinelandia", zona="Segundo Piso", es_torre=False),
                   "L2": N(nombre="Casino", zona="Segundo Piso", es_torre=False),
                   "L3": N(nombre="HAMBURGO", zona="Plazoleta Dunas", es_torre=False),
                   "L4": N(nombre="Clínica", zona="", es_torre=True)})
    for msg in ("qué hay en el segundo piso", "que locales hay en la zona terrazas"):
        e = N(accion="aclarar", ids=[], es_local_concreto=False, tambien=[], certeza="baja")
        _pasillo_completo(N(mensaje=msg, traza=N(alerta=al.append)), d, e, normalizar)
        assert e.accion == "locales" and sorted(e.ids) == ["L1", "L2"], (msg, e)
    e = N(accion="aclarar", ids=[], es_local_concreto=False, tambien=[], certeza="baja")
    _pasillo_completo(N(mensaje="qué consultorios hay en el segundo piso de la torre", traza=N(alerta=al.append)), d, e,
                      normalizar)
    assert e.accion == "aclarar"


def test_trazas_del_30_12():
    """30/12: «¿cuántos locales hay?» → «no encontré un local que lo ofrezca»; «hamburgo» → lista de hamburgueserías;
    «Optica americana» → «Optica AMERICANINO»; «dame todas las marcas» → 125 locales (15 000 caracteres)."""
    from types import SimpleNamespace as N
    import any3.harness as harness
    from any.conocimiento import catalogo
    from any.conocimiento.catalogo import Local
    from any.conocimiento.texto import normalizar
    from any.nucleo import guardias
    from any3.cerebro import _conteo_de_locales, _solo_el_nombre_de_un_local
    from any3.directorio import conteo_de_locales

    assert not hasattr(harness, "_es_consulta_cantidad_total_locales")      # el parche por frases ya no está

    def loc(i, nombre, zona="Pasillo Vélez", rubro="Moda y vestuario", productos=(), torre=False, servicio=False):
        return Local(id=i, nombre=nombre, numero="", zona=zona, rubro=rubro, productos=list(productos), descripcion="",
                     horario="", telefono="", whatsapp=None, carta_link=None, categoria="", es_torre=torre,
                     es_servicio=servicio, es_cine=False)
    ls = {"L1": loc(1, "HAMBURGO 1718", "Plazoleta Dunas", "Restaurante", ["hamburguesas", "perros calientes"]),
          "L2": loc(2, "12B Burger Angus", "Plazoleta de Comidas La Ceiba", "Restaurante", ["hamburguesas"]),
          "L3": loc(3, "Zirus Pizza", "Plazoleta de Comidas La Ceiba", "Restaurante", ["pizza", "panzarotti"]),
          "L4": loc(4, "Alma Rooftop", "Paseo Chicamocha", "Restaurante", ["pizza", "cervezas"]),
          "L5": loc(5, "Optica americana", "Paseo Chicamocha", "Droguería, óptica y ortopedia", ["gafas"]),
          "L6": loc(6, "Americanino"),
          "L7": loc(7, "Pollo Árabe", "Plazoleta de Comidas La Ceiba", "Restaurante", ["pollo broaster"]),
          "L8": loc(8, "Jarris", "Plazoleta de Comidas La Ceiba", "Restaurante", ["pollo broaster"]),
          "L9": loc(9, "Clínica", torre=True), "L10": loc(10, "Administración del Centro Comercial", servicio=True)}

    # 1. El conteo lo hace el código: comerciales sin Torre ni servicios, por categoría y por zona
    texto = conteo_de_locales(list(ls.values()))
    assert "tiene 8 locales comerciales activos" in texto and "Restaurante: 6" in texto, texto
    assert "Plazoleta de Comidas La Ceiba: 4" in texto and "tiene 1 oficina o consultorio" in texto, texto
    d = N(locales=ls, info={"K1": {"titulo": "Horario", "fuente": "info_mall"},
                            "K2": {"titulo": "Cantidad de locales", "fuente": "conteo"}})
    al = []
    ctx = lambda m: N(mensaje=m, traza=N(alerta=al.append))
    for m in ("Cuantos locales hay ?", "cuántos locales tiene el CC", "cuantas tiendas hay en el mall",
              "cuantos restaurantes hay"):
        e = N(accion="no_hay", ids=[], info_ids=[], es_local_concreto=False, tambien=[])
        _conteo_de_locales(ctx(m), d, e, normalizar)
        assert e.accion == "info" and e.info_ids == ["K2"], (m, e)
    e = N(accion="locales", ids=[f"L{i}" for i in range(125)], info_ids=[], es_local_concreto=False, tambien=[])
    _conteo_de_locales(ctx("Quiero todas las marcas"), d, e, normalizar)
    assert e.accion == "info" and e.ids == [], e
    e = N(accion="no_hay", ids=[], info_ids=[], es_local_concreto=False, tambien=[])
    _conteo_de_locales(ctx("cuántos locales venden empanadas"), d, e, normalizar)
    assert e.accion == "no_hay", e          # una búsqueda de producto no es el conteo

    # 2. «hamburgo» es el local; «pizza» o «pollo» son productos que venden varios
    e = N(accion="locales", ids=["L1", "L2"], es_local_concreto=False, tambien=[], tambien_producto="")
    _solo_el_nombre_de_un_local(ctx("hamburgo"), d, e, normalizar)
    assert e.ids == ["L1"] and e.es_local_concreto, e
    for m in ("pizza", "pollo"):
        e = N(accion="locales", ids=["L3", "L4", "L7", "L8"], es_local_concreto=False, tambien=[], tambien_producto="")
        _solo_el_nombre_de_un_local(ctx(m), d, e, normalizar)
        assert len(e.ids) == 4 and not e.es_local_concreto, (m, e)

    # 3. «Optica americana» no se «corrige» a AMERICANINO aunque no venga en los datos del turno
    original = catalogo.locales
    catalogo.locales = lambda db, **k: list(ls.values())
    try:
        c = N(db=None, traza=N(alerta=al.append, pasos=[{"paso": "datos_reunidos",
                                                           "detalle": {"hechos": {"nombre": "Americanino"}}}]))
        t = guardias._corregir_nombres(c, "• *OPTICA AMERICANA* — Paseo Chicamocha\n• *AMERICANINO* — Pasillo Vélez")
        assert "OPTICA AMERICANA" in t and "Optica AMERICANINO" not in t, t
    finally:
        catalogo.locales = original


def test_base_del_21_12():
    """21/12: «ese pasillo Jumbo no existe, se llama Paseo San Gil»; solo hay 2 pisos y dieron el de cada local."""
    from types import SimpleNamespace as N
    from any.conocimiento.catalogo import ZONAS_OFICIALES, Local
    from any.flujos.locales import linea_lista
    from any.nucleo import guardias
    assert "Pasillo Jumbo" not in ZONAS_OFICIALES + guardias.ZONAS
    al = []
    t = guardias._corregir_pasillos(N(traza=N(alerta=al.append)), "Levi's queda en el Pasillo Jumbo, local 114.")
    assert "Paseo San Gil" in t and "Pasillo Jumbo" not in t, t
    loc = Local(id=1, nombre="Levi's", numero="114", zona="Paseo San Gil", rubro="Moda", productos=[], descripcion="",
                horario="", telefono="3232441717", whatsapp="https://wa.me/573232441717", carta_link=None, categoria="",
                es_torre=False, es_servicio=False, es_cine=False, piso="Primer piso")
    assert loc.ficha()["piso"] == "Primer piso"
    assert linea_lista(loc).startswith("• *Levi's* — Paseo San Gil · Primer piso"), linea_lista(loc)
    loc.zona, loc.piso = "Segundo Piso", "Segundo piso"
    assert linea_lista(loc).startswith("• *Levi's* — Segundo Piso\n"), linea_lista(loc)


def test_fotos_con_nombre_de_conocimiento():
    """21/12: los cajeros tienen una foto cada uno. Con nombre («Cajero Bancolombia») Any manda la que preguntan;
    si preguntan en general, todas. La columna caption se agrega sola en una base vieja."""
    from models.database import SessionLocal, _agregar_columnas_nuevas
    from models.entity_photo import EntityPhoto
    from models.knowledge import KnowledgeEntry
    from any.conocimiento.buscador import Fragmento
    from any.flujos.servicios_mall import fotos_de_conocimiento
    _agregar_columnas_nuevas()
    db = SessionLocal()
    k = KnowledgeEntry(title="Cajeros (prueba fotos)", content="Hay cajeros Davivienda, Banco de Bogotá y Bancolombia.",
                       active=True)
    db.add(k)
    db.commit()
    fotos = [EntityPhoto(entity_type="knowledge", entity_id=k.id, photo_url=f"https://x/{n}.jpg", label="principal",
                         caption=c) for n, c in enumerate(["Cajero Davivienda", "Cajero Banco de Bogotá",
                                                           "Cajero Bancolombia"])]
    db.add_all(fotos)
    db.commit()
    try:
        fr = [Fragmento(k.title, k.content, "conocimiento", id=k.id)]
        uno = fotos_de_conocimiento(db, fr, "dónde está el cajero de bancolombia?")
        assert [a.leyenda for a in uno] == ["Cajero Bancolombia"], uno
        bog = fotos_de_conocimiento(db, fr, "hay cajero del banco de bogota")
        assert [a.leyenda for a in bog] == ["Cajero Banco de Bogotá"], bog
        todos = fotos_de_conocimiento(db, fr, "dónde hay cajeros?")
        assert len(todos) == 3 and all(a.tipo == "imagen" and a.url for a in todos), todos
        otro = fotos_de_conocimiento(db, [Fragmento("Parqueadero", "x", "info_mall")] + fr, "cuánto vale el parqueadero")
        assert otro == [], otro      # la respuesta principal no es la de los cajeros: no se mandan sus fotos
    finally:
        for f in fotos:
            db.delete(f)
        db.delete(k)
        db.commit()
        db.close()


def test_hilo_se_renueva_solo():
    """26/11: el hilo no se pega a temas viejos. Después de una pausa larga lo anterior no es contexto, y lo
    recordado (local, evento…) que no se vuelve a mencionar en 3 turnos se olvida solo."""
    from datetime import datetime, timedelta
    from any.config import ZONA_HORARIA
    from any.nucleo import estado as est
    from any.nucleo.guardias import borrar_datos
    db = _db()
    est.asegurar_tablas(db)
    tel, ahora = "prueba-hilo", datetime.now(ZONA_HORARIA)
    borrar_datos(db, tel)
    try:
        for i, (m, txt) in enumerate([(120, "viejo"), (118, "resp vieja"), (10, "ejercicio"), (9, "lista"), (1, "yoga")]):
            est.guardar_turno(db, tel, "A", "user" if i % 2 == 0 else "assistant", txt, ahora - timedelta(minutes=m))
        h, nueva = est.cargar_historial(db, tel, ahora)
        assert [t.texto for t in h] == ["ejercicio", "lista", "yoga"] and not nueva
        e = est.cargar_estado(db, tel, ahora)
        e.recordar({"local": "Apice", "evento": "Casa del Libro"})
        est.guardar_estado(db, e, ahora)
        for k in range(1, 4):
            t = ahora + timedelta(minutes=k)
            e = est.cargar_estado(db, tel, t)
            e.recordar({"local": "Gimnasio Cajasan"} if k == 1 else {})
            est.guardar_estado(db, e, t)
        assert est.cargar_estado(db, tel, ahora + timedelta(minutes=4)).ultimas_entidades == {"local": "Gimnasio Cajasan"}
        assert est.cargar_estado(db, tel, ahora + timedelta(minutes=80)).ultimas_entidades == {}
    finally:
        borrar_datos(db, tel)


def test_promos_de_un_local_con_imagenes():
    """26/11 (Jumbo): «cuando pregunten por ofertas, promociones o descuentos, se envían estas imágenes». Las de un día
    de la semana van primero si son de hoy, y de pasada solo se ofrecen ese día."""
    import asyncio
    from datetime import datetime
    from any.config import ZONA_HORARIA
    from any.flujos import sorteos_promos as sp
    from any.flujos.base import Datos
    from any.nucleo import promociones
    from any.nucleo.estado import EstadoSesion
    from any.nucleo.tipos import Contexto, Decision
    from any.nucleo.trazas import Traza
    from any.conocimiento.catalogo import locales
    from models.marketing import Marketing
    db = _db()
    loc = next(l for l in locales(db) if not l.es_torre and not l.es_servicio)
    jueves = datetime(2026, 11, 26, 18, 0, tzinfo=ZONA_HORARIA)
    nuevas = [Marketing(title=f"Prueba {d} de algo", description=f"Todos los {d} en la tienda: 20% de descuento.",
                        store_id=loc.id, priority=3, active=True, photo_url=f"https://x/{d}.jpg")
              for d in ("lunes", "jueves")]
    nuevas.append(Marketing(title="Prueba Black", description="40% en toda la tienda.", store_id=loc.id, priority=3,
                            active=True, valid_until="30/11/2026", photo_url="https://x/black.jpg"))
    db.add_all(nuevas)
    db.commit()
    try:
        def ctx(msg):
            c = Contexto(db=db, telefono="prueba-promos-local", nombre="x", mensaje=msg, ahora=jueves, historial=[],
                         sesion_nueva=False, estado=EstadoSesion("prueba-promos-local"), traza=Traza("x", "x", "prueba"))
            c.decision = Decision("locales", {"local": loc.nombre}, False, msg, "", "t")
            return c
        d = Datos()
        sp.sumar_promos_del_local(ctx(f"¿{loc.nombre} tiene descuentos?"), loc.nombre, d)
        titulos = [p["titulo"] for p in d.hechos["promociones_vigentes_de_este_local"]]
        assert titulos.index("Prueba jueves de algo") < titulos.index("Prueba lunes de algo")
        # 27/11 pregunta general: el texto de todas y UNA sola foto, la más actual (la del jueves, hoy)
        assert [a.url for a in d.adjuntos] == ["https://x/jueves.jpg"] and len(titulos) == 3
        d = Datos()
        sp.sumar_promos_del_local(ctx(f"¿Qué promociones tiene {loc.nombre} el lunes?"), loc.nombre, d)
        assert [a.url for a in d.adjuntos] == ["https://x/lunes.jpg"]
        assert [p["titulo"] for p in d.hechos["promociones_vigentes_de_este_local"]] == ["Prueba lunes de algo"]
        d = Datos()
        sp.sumar_promos_del_local(ctx(f"¿Dónde queda {loc.nombre}?"), loc.nombre, d)
        titulos = [p["titulo"] for p in d.hechos.get("promociones_vigentes_de_este_local", [])]
        assert not d.adjuntos and "Prueba lunes de algo" not in titulos and "Prueba jueves de algo" in titulos
        # 27/11: el cerebro elige casi todas → es pregunta general: texto de todas, imágenes solo de hoy
        c = ctx(f"¿{loc.nombre} tiene promociones?")
        d = Datos()
        sp.enfocar(c, d, nuevas, [], [loc.id])
        assert len(d.hechos["promociones"]) == 3 and [a.url for a in d.adjuntos] == ["https://x/jueves.jpg"]
        d = asyncio.run(sp.SorteosPromos().reunir(ctx(f"promociones de {loc.nombre}")))
        assert [a.url for a in d.adjuntos] == ["https://x/jueves.jpg"] and len(d.hechos["promociones"]) == 3
        # una en especial → esa, con su foto
        d = Datos()
        sp.enfocar(ctx("más información de la Black"), d, [nuevas[2]], [], [loc.id])
        assert [a.url for a in d.adjuntos] == ["https://x/black.jpg"]
        pasada = [x[4]["nombre"] for x in promociones.vigentes(db, jueves.date())]
        assert "Prueba jueves de algo" in pasada and "Prueba lunes de algo" not in pasada
    finally:
        for m in nuevas:
            db.delete(m)
        db.commit()


def test_novedades_una_sola_foto():
    """27/11: «¿qué hay este mes en el mall?» → eventos, sorteos y promociones en el texto, y UNA foto: la más actual."""
    import asyncio
    from datetime import datetime
    from any.config import ZONA_HORARIA
    from any.flujos import novedades
    from any.flujos.la_mas_actual import elegir
    from any.nucleo.estado import EstadoSesion
    from any.nucleo.tipos import Contexto, Decision
    from any.nucleo.trazas import Traza
    from models.event import Event
    from models.marketing import Marketing
    assert novedades.es_pregunta_general("¿Qué hay este mes en el mall?")
    assert novedades.es_pregunta_general("que planes hay para el fin de semana en el centro comercial")
    assert not novedades.es_pregunta_general("¿qué eventos hay este mes?")
    assert not novedades.es_pregunta_general("¿qué promociones hay en el mall?")
    assert novedades.es_pregunta_general("no me refiero a todo lo que hay para hacer eventos sorteos o promociones")
    assert novedades.es_pregunta_general_fuerte("¿Qué hay este mes en el mall?")     # aunque el cerebro elija locales
    assert not novedades.es_pregunta_general_fuerte("¿qué hay en el mall de zapatos?")
    from any3.harness import _limpiar_formato
    t = _limpiar_formato("• *Koaj* – 10 %\n\n📎 https://chatbotcc-production.up.railway.app/uploads/6a36.jpg  \n\n¿Algo más?")
    assert "uploads" not in t and "Koaj" in t and "¿Algo más?" in t
    db = _db()
    jueves = datetime(2026, 11, 26, 18, 0, tzinfo=ZONA_HORARIA)
    ev_hoy = Event(name="Prueba evento de hoy", date="26/11/2026", time="5:00 p. m.", location="Plazoleta",
                   description="prueba", photo_url="https://x/evento_hoy.jpg")
    ev_lejos = Event(name="Prueba evento lejano", date="20/12/2026", location="Plazoleta", description="prueba",
                     photo_url="https://x/evento_lejos.jpg")
    promo = Marketing(title="Prueba jueves de novedades", description="Todos los jueves: 10%.", priority=5, active=True,
                      photo_url="https://x/promo_jueves.jpg")
    db.add_all([ev_hoy, ev_lejos, promo])
    db.commit()
    try:
        assert elegir(db, jueves.date(), eventos=[ev_lejos, ev_hoy], promos=[promo]).url == "https://x/evento_hoy.jpg"
        assert elegir(db, jueves.date(), eventos=[ev_lejos], promos=[promo]).url == "https://x/promo_jueves.jpg"
        c = Contexto(db=db, telefono="prueba-novedades", nombre="x", mensaje="¿Qué hay este mes en el mall?",
                     ahora=jueves, historial=[], sesion_nueva=False, estado=EstadoSesion("prueba-novedades"),
                     traza=Traza("x", "x", "prueba"))
        c.decision = Decision("eventos", {}, False, c.mensaje, "", "t")
        d = asyncio.run(novedades.reunir(c))
        assert [a.url for a in d.adjuntos if a.tipo == "imagen"] == ["https://x/evento_hoy.jpg"]
        assert {"eventos_vigentes", "sorteos_vigentes", "promociones_por_local"} <= set(d.hechos)
        assert "afiches" not in d.meta
    finally:
        for x in (ev_hoy, ev_lejos, promo):
            db.delete(x)
        db.commit()


def test_fallas_del_27_11():
    """27/11: doctora por nombre, horario en lista, dos «De paso», piso que dice el propio dato."""
    from types import SimpleNamespace as N
    from any.conocimiento.personas import locales_por_persona
    from any.flujos.locales import linea_lista
    from any.nucleo import promociones
    L = [N(nombre="Mediwork", descripcion="Especialistas: nutricionista Juliana Pinto; neurocirujano Dr. Diego Devia."),
         N(nombre="Clínica X", descripcion="Torre Médica, piso 2.")]
    assert [l.nombre for l in locales_por_persona("Quiero una cita con la dra. juliana pinto", L)] == ["Mediwork"]
    assert locales_por_persona("quiero cita en la torre médica", L) == []
    loc = N(nombre="ESSA", zona="Plazoleta Guanentá", es_torre=False, whatsapp=None, fijo=None, horario="Lun-Vie 7 a 4",
            descripcion="", productos=[], carta_link=None)
    assert "🕒 Lun-Vie 7 a 4" in linea_lista(loc, con_horario=True) and "🕒" not in linea_lista(loc)

    class _DB:
        def add(self, x): pass
        def commit(self): pass
        def rollback(self): pass
    from datetime import datetime
    ctx = N(db=_DB(), telefono="x", ahora=datetime(2026, 11, 27))
    promo = {"entity_type": "marketing", "entity_id": 1, "datos": {"tipo": "promocion", "nombre":
             "Black en STOP JEANS: hasta 50% en referencias seleccionadas", "detalle": "Hasta 50%.", "hasta": "30/11/2026"}}
    t, agregada = promociones.asegurar(ctx, promo, "No está.\n\nDe paso: Black en STOP JEANS – hasta 50 % en referencias.")
    assert not agregada and t.count("De paso") == 1
    t, agregada = promociones.asegurar(ctx, promo, "Hola.\n\nDe paso: Feria Navideña todo el mes.")
    assert agregada and t.count("De paso") == 1 and "STOP JEANS" in t
    assert promociones._corto("Uno dos tres. Cuatro cinco seis siete ocho nueve diez once doce.", 20).endswith(".")


def test_no_encontrado_segun_que():
    """27/11 (administración): nada de «no lo tengo registrado». Un negocio por su nombre → «no queda aquí»;
    un producto → «no encontré un local que lo ofrezca»; un dato del centro comercial → Punto de Información."""
    from types import SimpleNamespace as N
    from any.conocimiento.no_encontrado import como_responder_no_hay, suavizar, tipo_de_no_hay
    from models.store import Store
    db = _db()
    s = Store(name="Prueba Fenalcito", category="Local Comercial", floor="Nivel 1", location_hint="", active=False)
    db.add(s)
    db.commit()
    try:
        pasos = []
        ctx = N(db=db, mensaje="¿Prueba Fenalcito queda en el cc?", traza=N(paso=lambda *a: pasos.append(a)))
        el = N(busqueda="Prueba Fenalcito", no_hay_tipo="")
        assert tipo_de_no_hay(ctx, el)[0] == "nombre"
        tipo, como, _ = como_responder_no_hay(ctx, el)
        assert "no queda en el Centro Comercial El Puente" in como and pasos and pasos[0][0] == "no_queda_aqui"
        ctx.mensaje = "¿dónde venden repuestos de lavadora?"
        assert tipo_de_no_hay(ctx, N(busqueda="repuestos de lavadora", no_hay_tipo=""))[0] == "producto"
        ctx.mensaje = "¿hay wifi?"
        assert tipo_de_no_hay(ctx, N(busqueda="wifi", no_hay_tipo=""))[0] == "dato_mall"
        assert tipo_de_no_hay(ctx, N(busqueda="Éxito", no_hay_tipo="nombre"))[0] == "nombre"
    finally:
        db.delete(s)
        db.commit()
    t = suavizar("¡Uy! La Dra. X no está registrada en nuestro directorio del Centro Comercial El Puente.")
    assert "registrad" not in t and "directorio" not in t
    assert suavizar("Mira el directorio de la Torre Médica") == "Mira el directorio de la Torre Médica"


def test_evento_semanal_dentro_de_un_rango():
    """01/12: «Cine 5 Estrellas Navideño», 05/12 al 26/12, todos los sábados → solo esos sábados son «hoy»."""
    from datetime import date
    from types import SimpleNamespace as N
    from any.flujos.eventos import ficha_evento
    e = N(name="Cine 5 Estrellas Navideño", date="05/12/2026 al 26/12/2026", time="Sábados 6:00 - 8:00 p. m.",
          location="Teatrino", description="Todos los sábados de diciembre, de 6:00 p. m. a 8:00 p. m.")
    assert ficha_evento(e, date(2026, 12, 5))["es_hoy"] is True
    f = ficha_evento(e, date(2026, 12, 8))
    assert f["es_hoy"] is False and f["proxima_vez"] == "sábado 12/12/2026"
    n = N(name="Novenas", date="15/12/2026 al 23/12/2026", time="6:00 p. m.", location="x", description="Del 15 al 23.")
    assert ficha_evento(n, date(2026, 12, 16))["es_hoy"] is True


def test_programador_del_mes():
    """01/12: «Programación de diciembre en El Puente» es UN evento con todas las actividades del mes (una por línea,
    como la Casa del Libro) y el programador completo como afiche. El código calcula cuáles faltan, encuentra la
    actividad que piden («las novenas») y, si la respuesta da el programa y se salta una actividad u hora, la agrega."""
    import asyncio
    from datetime import date, datetime
    from types import SimpleNamespace as N
    from any.config import ZONA_HORARIA
    from any.flujos import novedades
    from any.flujos.eventos import Eventos, actividades, es_programacion_del_mall, evento_mencionado, ficha_evento
    from any.nucleo.estado import EstadoSesion
    from any.nucleo.tipos import Contexto, Decision
    from any.nucleo.trazas import Traza
    from any3.harness import _eventos_completos
    from any.flujos.base import Datos
    from models.event import Event
    assert es_programacion_del_mall(N(name="Programación de diciembre en El Puente"))
    assert not es_programacion_del_mall(N(name="Programa cultural de diciembre en la Casa del Libro"))
    desc = ("Programación de diciembre. Actividades:\n"
            "• Todo diciembre, desde las 5:30 p. m. — Noches llenas de Luz y Color: alumbrado.\n"
            "• Sáb 05/12, 12/12, 19/12 y 26/12, 6:00 p. m. a 8:00 p. m. — Cine 5 Estrellas Navideño: Teatrino.\n"
            "• Del mar 15/12 al mié 23/12, 6:00 p. m. — Novenas de Aguinaldo: Plazoleta Guanentá.\n"
            "• Mié 02/12, 7:00 p. m. — Prueba que ya pasó: x.\n"
            "• Hasta el 31/01/2027 — El Latido Millonario: facturas.\n"
            "• Desde el mar 15/12 — Horario de temporada navideña: 10 a 9.\n"
            "Mayor información: 317 432 0138.")
    ev = N(name="Programación de diciembre en El Puente", date="01/12/2026 al 31/12/2026", time="Según la actividad",
           location="Centro Comercial El Puente", description=desc, id=1)
    est = {a["titulo"]: a["estado"] for a in actividades(ev, date(2026, 12, 16))}
    assert est == {"Noches llenas de Luz y Color": "vigente", "Cine 5 Estrellas Navideño": "próxima",
                   "Novenas de Aguinaldo": "hoy", "Prueba que ya pasó": "ya pasó", "El Latido Millonario": "vigente",
                   "Horario de temporada navideña": "vigente"}, est     # 10/12: «hasta/desde» no es «HOY»
    assert actividades(ev, date(2026, 12, 5))[1]["estado"] == "hoy"
    f = ficha_evento(ev, date(2026, 12, 16))
    assert "•" not in f["descripcion"] and "317 432 0138" in f["descripcion"]
    assert any(a.startswith("HOY · ") and "Novenas" in a for a in f["actividades_que_faltan"])
    assert f["actividades_que_ya_pasaron"] == ["Mié 02/12, 7:00 p. m. — Prueba que ya pasó: x."]
    otro = N(name="Feria Navideña", description="Decoración.", date="18/12/2026", id=2)
    assert evento_mencionado([otro, ev], "¿a qué hora son las novenas?") is ev
    assert evento_mencionado([otro, ev], "¿dónde es la feria navideña?") is otro
    assert evento_mencionado([otro, ev], "¿qué hay de comer?") is None
    # el código agrega lo que la respuesta se saltó (con su hora), sin duplicar lo que sí dijo
    d = Datos(hechos={"evento": f})
    t = ("• Cine 5 Estrellas Navideño: sábados 19 y 26/12, 6:00 p. m.\n• Novenas de Aguinaldo: hoy, 6 p. m.\n"
         "• Noches llenas de Luz y Color: desde las 5:30 p. m.\n• Latido Millonario: hasta el 31/01/2027\n¿Algo más?")
    out = _eventos_completos(d, t)
    assert out.count("Horario de temporada") == 1 and out.count("Cine 5") == 1 and out.count("Novenas") == 1, out
    assert out.strip().endswith("¿Algo más?")
    cdl = {"actividades_que_faltan": ["Mié 02/12, 5:30 p. m. — Cineforo: «Las Bravas».",
                                      "Mié 09/12, 5:30 p. m. — Cineforo: «Retrospectiva Social».",
                                      "Jue 10/12, 4:30 p. m. — Lanzamiento de página web: x.",
                                      "Vie 11/12, 4:30 p. m. — Recital poético «El eco de Ellas»: x."]}
    t3 = ("• Mié 2/12, 5:30 p. m. – Cineforo «Las Bravas»\n• Jue 10/12, 4:30 p. m. – Lanzamiento de página web\n"
          "• Vie 11/12, 4:30 p. m. – Recital «El eco de Ellas»")
    o3 = _eventos_completos(Datos(hechos={"evento": cdl}), t3)
    assert o3.count("Cineforo") == 2 and "Retrospectiva" in o3 and o3.count("Recital") == 1, o3
    from any.flujos.eventos import ficha_para_lista, linea_corta
    assert linea_corta("Mié 02/12, 5:30 p. m. — Cineforo: proyección de la película «Las Bravas». Invita: X.") == \
        "Mié 02/12 · 5:30 p. m. — Cineforo «Las Bravas»"
    assert linea_corta("Del mar 15/12 al mié 23/12, 6:00 p. m. — Novenas de Aguinaldo: ¡tradición! Misa. En la "
                       "Plazoleta Guanentá.") == "Del mar 15/12 al mié 23/12 · 6:00 p. m. — Novenas de Aguinaldo · Plazoleta Guanentá"
    fl = ficha_para_lista(ev, date(2026, 12, 16))
    assert all("—" in a and len(a) < 100 for a in fl["actividades_que_faltan"]) and fl["actividades_que_ya_pasaron"] == 1
    t2 = "Las *Novenas de Aguinaldo* son hoy a las 6:00 p. m. en la Plazoleta Guanentá."
    assert _eventos_completos(d, t2) == t2          # preguntó por UNA actividad: no se le pega el programa
    db = _db()
    dia = datetime(2026, 12, 16, 18, 0, tzinfo=ZONA_HORARIA)
    prog = Event(name=ev.name, date=ev.date, time=ev.time, location=ev.location, description=desc,
                 photo_url="https://x/programador.jpg")
    feria = Event(name="Prueba feria del programador", date="18/12/2026", location="Lobby", description="prueba",
                  photo_url="https://x/feria.jpg")
    db.add_all([prog, feria])
    db.commit()

    def ctx(msg, evento=None):
        c = Contexto(db=db, telefono="prueba-prog", nombre="x", mensaje=msg, ahora=dia, historial=[],
                     sesion_nueva=False, estado=EstadoSesion("prueba-prog"), traza=Traza("x", "x", "prueba"))
        c.decision = Decision("eventos", {"evento": evento} if evento else {}, False, msg, "", "t")
        return c
    try:
        r = asyncio.run(Eventos().reunir(ctx("¿qué eventos hay en diciembre?")))
        assert [a.url for a in r.adjuntos if a.tipo == "imagen"] == ["https://x/programador.jpg"]
        assert prog.name in [x["nombre"] for x in r.hechos["eventos_vigentes"]] and "programas" in r.hechos
        r = asyncio.run(Eventos().reunir(ctx("¿a qué hora son las novenas?")))
        assert r.hechos["evento"]["nombre"] == prog.name and "como_responder" in r.hechos
        assert [a.url for a in r.adjuntos if a.tipo == "imagen"] == ["https://x/programador.jpg"]
        r = asyncio.run(Eventos().reunir(ctx("¿cuándo es la feria del programador?", evento=feria.name)))
        assert [a.url for a in r.adjuntos if a.tipo == "imagen"] == ["https://x/feria.jpg"]
        r = asyncio.run(novedades.reunir(ctx("¿Qué hay este mes en el mall?")))
        assert [a.url for a in r.adjuntos if a.tipo == "imagen"] == ["https://x/programador.jpg"]
        from any3.directorio import construir
        linea = next(l for l in construir(db, dia.date()).texto.split("\n") if prog.name in l)
        assert "PROGRAMACIÓN DEL MES" in linea and "Novenas de Aguinaldo" in linea and "ya pasó" not in linea
    finally:
        for x in (prog, feria):
            db.delete(x)
        db.commit()


# ── Mini corredor ─────────────────────────────────────────────────

def main():
    import logging
    logging.disable(logging.WARNING)
    filtro = sys.argv[1] if len(sys.argv) > 1 else ""
    pruebas = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and filtro in n]
    ok = 0
    for n, f in pruebas:
        try:
            f()
            ok += 1
            print(f"✅ {n}")
        except Exception:
            print(f"❌ {n}")
            traceback.print_exc(limit=3)
    print(f"\n{ok}/{len(pruebas)} pruebas bien")
    sys.exit(0 if ok == len(pruebas) else 1)


if __name__ == "__main__":
    main()