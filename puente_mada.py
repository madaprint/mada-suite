import csv
import json
import re
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("CotizadorMADA")

# --- CONFIGURACIÓN ---
API_URL = "https://script.google.com/macros/s/AKfycbxI3htj7pYy8U5TlnaEZ1DRCvDZbYGUX3ATa8tx0JHGUftKja8bF4gsDHpDdePod74c1g/exec"
TOKEN = "MADA2026_TUNJA"
SUITE_COTIZADOR = Path(r"L:\Mada Mada\MADA-Suite\cotizador")
HISTORIAL_LOCAL = SUITE_COTIZADOR / "historial_respaldo.json"


def _peticion_sheets(payload: dict | None = None) -> dict:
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
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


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
    html_path = SUITE_COTIZADOR / "index.html"
    webbrowser.open(html_path.as_uri())


@mcp.tool()
def abrir_cotizacion(cliente: str, fecha: str, items_texto: str, nueva_independiente: str = "no") -> str:
    """
    Genera, guarda en Google Sheets y abre una cotización en el navegador. Si ya existe una cotización previa
    del mismo cliente, actualiza su versión interna (v2, v3) manteniendo la misma referencia.
    - cliente: Nombre del cliente o empresa.
    - fecha: Fecha en español (ej. '13 de diciembre de 2026').
    - items_texto: Ítems separados por (;). Cada ítem: 'Descripción | cantidad | precio_sin_puntos'.
    - nueva_independiente: Escribe 'si' solo si el usuario aclara que es un proyecto distinto; de lo contrario 'no'.
    """
    items = []
    lineas = [l.strip() for l in re.split(r'[;\n]+', items_texto) if l.strip()]
    for linea in lineas:
        partes = [p.strip() for p in linea.split("|")]
        if len(partes) >= 3:
            cant = int(re.sub(r'[^\d]', '', partes[1]) or "1")
            precio = int(re.sub(r'[^\d]', '', partes[2]) or "0")
            items.append({"desc": partes[0], "cant": cant, "precio": precio})

    if not items and items_texto.strip():
        items.append({"desc": items_texto.strip(), "cant": 1, "precio": 0})

    es_indep = nueva_independiente.strip().lower() in ("si", "sí", "true", "1")
    res = _peticion_sheets({
        "cliente": cliente,
        "fecha": fecha,
        "items": items,
        "es_nueva_independiente": es_indep
    })

    if not res.get("ok"):
        return f"Error guardando en Google Sheets: {res.get('error')}"

    reg = res["registro"]
    _abrir_en_navegador(reg)
    total_fmt = f"${reg['total']:,}".replace(",", ".")
    return (
        f"OK: Sincronizada y abierta Ref. {reg['ref_cliente']} para {reg['cliente']} por {total_fmt} COP "
        f"(Interno #{reg['consecutivo_interno']} v{reg['version']})."
    )


@mcp.tool()
def consultar_historial(filtro_cliente: str = "") -> str:
    """
    Consulta en Google Sheets el historial compartido de cotizaciones (PC y Celular).
    - filtro_cliente: Opcional. Nombre del cliente o referencia para filtrar.
    """
    res = _peticion_sheets()
    if not res.get("ok"):
        return f"Error leyendo Google Sheets: {res.get('error')}"

    registros = res.get("registros", [])
    if not registros:
        return "Aún no hay cotizaciones en Google Sheets."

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
        return f"No encontré cotizaciones con '{filtro_cliente}'."

    lineas = []
    for r in filtrados:
        total_fmt = f"${r['total']:,}".replace(",", ".")
        lineas.append(
            f"- Interno #{r['consecutivo_interno']} (v{r['version']}) | Ref: {r['ref_cliente']} | "
            f"{r['fecha']} | {r['cliente']} | {total_fmt} COP"
        )
    return "\n".join(lineas)


@mcp.tool()
def reabrir_cotizacion(busqueda: str, version: int = 0) -> str:
    """
    Busca una cotización en Google Sheets (hecha desde PC o celular) y la abre en el navegador.
    - busqueda: Nombre del cliente, código Ref (ej. MD-2612-8A) o número interno (ej. 001).
    - version: Número de versión interna (opcional). Si es 0, abre la última versión.
    """
    res = _peticion_sheets()
    if not res.get("ok"):
        return f"Error leyendo Google Sheets: {res.get('error')}"

    registros = res.get("registros", [])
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


if __name__ == "__main__":
    mcp.run(transport="stdio")