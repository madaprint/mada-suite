import json
import re
import ssl
import urllib.parse
import urllib.request
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("CotizadorMADA")

# --- CONFIGURACIÓN ---
API_URL = "https://script.google.com/macros/s/AKfycbxI3htj7pYy8U5TlnaEZ1DRCvDZbYGUX3ATa8tx0JHGUftKja8bF4gsDHpDdePod74c1g/exec"
TOKEN = "MADA_Cotizaciones_blindaje_05"
WEB_COTIZADOR_URL = "https://madaprint.com/mada-suite/cotizador/"
SUITE_COTIZADOR = Path(r"L:\Mada Mada\MADA-Suite\cotizador")
HISTORIAL_LOCAL = SUITE_COTIZADOR / "historial_respaldo.json"


def _cargar_local() -> list:
    if not HISTORIAL_LOCAL.exists():
        return []
    try:
        return json.loads(HISTORIAL_LOCAL.read_text(encoding="utf-8"))
    except Exception:
        return []


def _guardar_local(registros: list) -> None:
    HISTORIAL_LOCAL.write_text(
        json.dumps(registros, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def _peticion_sheets(payload: dict | None = None) -> dict:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    if payload is None:
        url = f"{API_URL}?token={urllib.parse.quote(TOKEN)}"
        req = urllib.request.Request(url, method="GET")
    else:
        payload["token"] = TOKEN
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            API_URL,
            data=data,
            headers={"Content-Type": "text/plain;charset=utf-8"},
            method="POST"
        )
    with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
        texto = resp.read().decode("utf-8")
        return json.loads(texto)


def _parsear_items(items_texto: str) -> list:
    items = []
    # Soporta múltiples ítems separados por salto de línea o '||'
    bloques = [b.strip() for b in re.split(r'(?:\r?\n|\|\|)+', str(items_texto)) if b.strip()]
    for bloque in bloques:
        # Si usa '|' lo divide por '|'; si el modelo usó ';' con 3 campos, lo divide por ';'
        if "|" in bloque:
            partes = [p.strip() for p in bloque.split("|")]
        elif bloque.count(";") >= 2:
            partes = [p.strip() for p in bloque.split(";")]
        else:
            partes = [bloque]

        if len(partes) >= 3:
            cant = int(re.sub(r'[^\d]', '', partes[1]) or "1")
            precio = int(re.sub(r'[^\d]', '', partes[2]) or "0")
            items.append({"desc": partes[0], "cant": cant, "precio": precio})
        elif partes[0]:
            items.append({"desc": partes[0], "cant": 1, "precio": 0})
    return items


def _abrir_en_navegador(registro: dict) -> None:
    payload = {
        "codigo": f"Ref. {registro['ref_cliente']}",
        "fecha": registro["fecha"],
        "cliente": registro["cliente"],
        "items": registro["items"]
    }
    datos_js = SUITE_COTIZADOR / "datos.js"
    datos_js.write_text(
        f"window.DATOS_LM = {json.dumps(payload, ensure_ascii=False, indent=2)};",
        encoding="utf-8"
    )
    webbrowser.open(f"{WEB_COTIZADOR_URL}?auto=1")


@mcp.tool()
def abrir_cotizacion(cliente: str, fecha: str, items_texto: str, nueva_independiente: str = "no") -> str:
    """
    Genera, guarda y abre una cotización en la web sincronizada con Google Sheets.
    - cliente: Nombre del cliente o empresa.
    - fecha: Fecha en español (ej. '13 de diciembre de 2026').
    - items_texto: Un ítem por línea con formato: 'Descripción | cantidad | precio_sin_puntos'.
    - nueva_independiente: Escribe 'si' solo si el usuario aclara que es un proyecto distinto; de lo contrario 'no'.
    """
    try:
        items = _parsear_items(items_texto)
        es_indep = str(nueva_independiente).strip().lower() in ("si", "sí", "true", "1")
        total = sum(it["cant"] * it["precio"] for it in items)

        nota_nube = "Sincronizada en Google Sheets"
        reg = None

        try:
            res = _peticion_sheets({
                "cliente": cliente,
                "fecha": fecha,
                "items": items,
                "es_nueva_independiente": es_indep
            })
            if res.get("ok") and res.get("registro"):
                reg = res["registro"]
            else:
                nota_nube = f"FALLO SHEETS: {res}"
        except Exception as e_net:
            nota_nube = f"FALLO RED SHEETS: {type(e_net).__name__}: {e_net}"

        locales = _cargar_local()
        if reg is None:
            previas = [r for r in locales if r["cliente"].strip().lower() == cliente.strip().lower()]
            if previas and not es_indep:
                ult = previas[-1]
                cons = ult["consecutivo_interno"]
                ref = ult["ref_cliente"]
                ver = ult["version"] + 1
            else:
                nums = [int(r["consecutivo_interno"]) for r in locales if str(r.get("consecutivo_interno", "")).isdigit()]
                sig = (max(nums) + 1) if nums else 1
                cons = f"{sig:03d}"
                ref = f"MD-{datetime.now().strftime('%y%m')}-{uuid.uuid4().hex[:3].upper()}"
                ver = 1
            reg = {
                "consecutivo_interno": cons,
                "ref_cliente": ref,
                "version": ver,
                "fecha": fecha,
                "cliente": cliente,
                "items": items,
                "total": total,
                "estado": "Enviada",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M")
            }

        locales.append(reg)
        _guardar_local(locales)
        _abrir_en_navegador(reg)

        total_fmt = f"${reg['total']:,}".replace(",", ".")
        return (
            f"Resultado ({nota_nube}): Ref. {reg['ref_cliente']} para {reg['cliente']} por {total_fmt} COP "
            f"(Interno #{reg['consecutivo_interno']} v{reg['version']})."
        )
    except Exception as e:
        return f"Error interno en abrir_cotizacion: {type(e).__name__}: {e}"


@mcp.tool()
def consultar_historial(filtro_cliente: str = "") -> str:
    """
    Consulta el historial de cotizaciones desde Google Sheets.
    - filtro_cliente: Opcional. Nombre del cliente o referencia para filtrar.
    """
    try:
        registros = []
        origen = "Google Sheets"
        try:
            res = _peticion_sheets()
            if res.get("ok"):
                registros = res.get("registros", [])
        except Exception:
            registros = _cargar_local()
            origen = "Respaldo Local"

        if not registros:
            return f"No hay cotizaciones registradas ({origen})."

        if filtro_cliente.strip():
            q = filtro_cliente.strip().lower()
            filtrados = [
                r for r in registros
                if q in r["cliente"].lower()
                or q in r["ref_cliente"].lower()
                or q in str(r["consecutivo_interno"])
            ]
        else:
            filtrados = registros[-10:]

        if not filtrados:
            return f"No encontré cotizaciones con '{filtro_cliente}' ({origen})."

        lineas = [f"Fuente: {origen}"]
        for r in filtrados:
            total_fmt = f"${r['total']:,}".replace(",", ".")
            lineas.append(
                f"- Interno #{r['consecutivo_interno']} (v{r['version']}) | Ref: {r['ref_cliente']} | "
                f"{r['fecha']} | {r['cliente']} | {total_fmt} COP"
            )
        return "\n".join(lineas)
    except Exception as e:
        return f"Error consultando historial: {type(e).__name__}: {e}"


@mcp.tool()
def reabrir_cotizacion(busqueda: str, version: int = 0) -> str:
    """
    Busca una cotización y la abre en la web.
    - busqueda: Nombre del cliente, código Ref (ej. MD-2612-8A) o número interno (ej. 001).
    - version: Número de versión interna (opcional). Si es 0, abre la última versión.
    """
    try:
        registros = []
        try:
            res = _peticion_sheets()
            if res.get("ok"):
                registros = res.get("registros", [])
        except Exception:
            registros = _cargar_local()

        q = busqueda.strip().lower().replace("ref.", "").strip()
        coincidencias = [
            r for r in registros
            if q in r["cliente"].lower()
            or q == r["ref_cliente"].lower()
            or q == str(r["consecutivo_interno"]).lower()
        ]
        if not coincidencias:
            return f"No encontré ninguna cotización con '{busqueda}'."

        if version > 0:
            elegida = next((r for r in coincidencias if r["version"] == version), None)
            if not elegida:
                return f"No existe la versión interna v{version}."
        else:
            elegida = max(coincidencias, key=lambda x: (int(x["consecutivo_interno"]), x["version"]))

        _abrir_en_navegador(elegida)
        return f"OK: Reabierta Ref. {elegida['ref_cliente']} (Interno #{elegida['consecutivo_interno']} v{elegida['version']}) de {elegida['cliente']}."
    except Exception as e:
        return f"Error al reabrir: {type(e).__name__}: {e}"


if __name__ == "__main__":
    mcp.run(transport="stdio")