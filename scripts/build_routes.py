#!/usr/bin/env python3
"""Genera rutas.json y un GeoJSON ligero por ruta a partir de tracks/*.gpx + tracks/*.txt.

Cada ruta = un GPX y un txt con el mismo nombre. Solo hace falta en el txt:
  nombre, dificultad (Fácil/Media/Dura), tipo (MTB/e-MTB), wikiloc, descripcion
Opcionales: autor (quien hizo/pasó la ruta); y, si los pones, mandan sobre el cálculo: tiempo, distancia, desnivel
"""
import json
import math
import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
TRACKS = ROOT / "tracks"

MIN_SPACING_M = 15      # separación mínima entre puntos del GeoJSON simplificado
ASC_THRESHOLD_M = 2     # ignora variaciones de altura menores (ruido del GPS)
# Tiempo estimado (si no pones "tiempo"): horas = km / VELOCIDAD + desnivel / SUBIDA
RITMO = {"MTB": (18, 700), "e-MTB": (18, 900)}   # (km/h, m de subida por hora)


def norm(s):
    s = unicodedata.normalize("NFD", s.strip().lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def haversine(a, b):
    r = 6371000
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def leer_gpx(path):
    root = ET.parse(path).getroot()
    for tag in ("trkpt", "rtept"):
        nodos = root.findall(".//{*}" + tag)
        if nodos:
            break
    pts = []
    for n in nodos:
        ele = n.find("{*}ele")
        pts.append((float(n.get("lat")), float(n.get("lon")),
                    float(ele.text) if ele is not None and ele.text else None))
    return pts


def desnivel_positivo(pts):
    eles = [p[2] for p in pts if p[2] is not None]
    if not eles:
        return 0
    total, ref = 0.0, eles[0]
    for e in eles[1:]:
        if e - ref >= ASC_THRESHOLD_M:
            total += e - ref
            ref = e
        elif ref - e >= ASC_THRESHOLD_M:
            ref = e
    return total


def suavizar(pts, ventana=3):
    """Media móvil de la altitud (quita el ruido del GPS para el perfil)."""
    out = []
    for i, p in enumerate(pts):
        if p[2] is None:
            out.append(p)
            continue
        vecinos = [q[2] for q in pts[max(0, i - ventana): i + ventana + 1] if q[2] is not None]
        out.append((p[0], p[1], sum(vecinos) / len(vecinos)))
    return out


def simplificar(pts):
    out = [pts[0]]
    for p in pts[1:-1]:
        if haversine(out[-1], p) >= MIN_SPACING_M:
            out.append(p)
    out.append(pts[-1])
    return out


def leer_txt(path):
    datos, clave = {}, None
    for linea in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-zÁÉÍÓÚáéíóú]+)\s*:\s*(.*)$", linea)
        if m:
            clave = norm(m.group(1))
            datos[clave] = m.group(2).strip()
        elif clave and linea.strip():
            datos[clave] += " " + linea.strip()
    return datos


def parse_tiempo(txt):
    txt = txt.strip().lower()
    m = re.match(r"^(\d+)\s*h\s*(\d+)?", txt) or re.match(r"^(\d+):(\d+)$", txt)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0)
    return int(float(txt))


def fmt_tiempo(minutos, tipo):
    return f"{minutos // 60}h {minutos % 60:02d}m {tipo}"


def tipo_norm(t):
    return "e-MTB" if norm(t or "").replace("-", "") in ("emtb", "ebike", "electrica") else "MTB"


DIFICULTADES = {
    "facil": "Fácil", "sencilla": "Fácil", "sencillo": "Fácil", "suave": "Fácil",
    "media": "Media", "medio": "Media", "moderada": "Media", "moderado": "Media", "normal": "Media",
    "dura": "Dura", "duro": "Dura", "dificil": "Dura", "exigente": "Dura",
}


def dificultad_norm(d):
    clave = norm(d or "")
    if clave not in DIFICULTADES:
        print(f"AVISO: dificultad '{d}' no reconocida; se usa Media")
    return DIFICULTADES.get(clave, "Media")


def main():
    rutas = []
    for gpx in sorted(TRACKS.glob("*.gpx")):
        txt = gpx.with_suffix(".txt")
        if not txt.exists():
            print(f"AVISO: {gpx.name} no tiene {txt.name}; se omite")
            continue
        pts = leer_gpx(gpx)
        if len(pts) < 2:
            print(f"AVISO: {gpx.name} no tiene puntos; se omite")
            continue
        d = leer_txt(txt)
        tipo = tipo_norm(d.get("tipo"))

        km_calc = sum(haversine(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) / 1000
        km = float(d["distancia"].replace(",", ".")) if d.get("distancia") else round(km_calc)
        asc = float(d["desnivel"]) if d.get("desnivel") else round(desnivel_positivo(pts))
        vel, sub = RITMO[tipo]
        minutos = parse_tiempo(d["tiempo"]) if d.get("tiempo") else round((km_calc / vel + asc / sub) * 60)

        geojson = {"type": "Feature", "properties": {"name": d.get("nombre", gpx.stem)},
                   "geometry": {"type": "LineString",
                                "coordinates": [[round(p[1], 5), round(p[0], 5)] + ([round(p[2])] if p[2] is not None else [])
                                                for p in simplificar(suavizar(pts))]}}
        (TRACKS / f"{gpx.stem}.geojson").write_text(json.dumps(geojson, separators=(",", ":")), encoding="utf-8")

        rutas.append({
            "id": gpx.stem,
            "name": d.get("nombre", gpx.stem),
            "distKm": km, "denvM": int(asc), "timeMin": minutos,
            "timeStr": fmt_tiempo(minutos, tipo),
            "diff": dificultad_norm(d.get("dificultad")),
            "tipo": tipo,
            "desc": d.get("descripcion", ""),
            "autor": d.get("autor", ""),
            "geojsonUrl": f"tracks/{quote(gpx.stem)}.geojson",
            "gpxUrl": f"tracks/{quote(gpx.stem)}.gpx",
            "wikilocUrl": d.get("wikiloc", ""),
            "startLat": round(pts[0][0], 5), "startLng": round(pts[0][1], 5),
        })
        print(f"OK {gpx.name}: {km} km, +{int(asc)} m, {fmt_tiempo(minutos, tipo)}")

    rutas.sort(key=lambda r: r["name"].casefold())
    (ROOT / "rutas.json").write_text(json.dumps(rutas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"rutas.json con {len(rutas)} rutas")


if __name__ == "__main__":
    main()
