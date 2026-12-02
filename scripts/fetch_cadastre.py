#!/usr/bin/env python3
"""Download cadastral geometries from the Agenzia delle Entrate INSPIRE WFS.

Reads config.json, finds the requested foglio (CadastralZoning) and parcels
(CadastralParcel), and writes GeoJSON, GPX and KML files into data/.

Stdlib only. Usage: python3 scripts/fetch_cadastre.py
"""
from __future__ import annotations

import json
import math
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WFS_URL = "https://wfs.cartografia.agenziaentrate.gov.it/inspire/wfs/owfs01.php"
SRS = "urn:ogc:def:crs:EPSG::6706"  # RDN2008 geographic, lat/lon axis order

NS = {
    "wfs": "http://www.opengis.net/wfs/2.0",
    "gml": "http://www.opengis.net/gml/3.2",
    "CP": "http://mapserver.gis.umn.edu/mapserver",
}


def wfs_get(typename: str, bbox: list[float]) -> ET.Element:
    params = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": typename,
        "SRSNAME": SRS,
        "BBOX": ",".join(f"{v:.6f}" for v in bbox),
    }
    url = f"{WFS_URL}?{urllib.parse.urlencode(params, safe=':,')}"
    req = urllib.request.Request(url, headers={"User-Agent": "murialdo-cadastre-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = resp.read()
    root = ET.fromstring(body)
    if root.tag.endswith("ServiceExceptionReport") or root.tag.endswith("ExceptionReport"):
        raise RuntimeError(f"WFS error for {typename}: {body[:500]!r}")
    return root


def parse_poslist(text: str) -> list[list[float]]:
    """GML posList in lat/lon order -> GeoJSON [lon, lat] ring."""
    vals = [float(v) for v in text.split()]
    return [[round(vals[i + 1], 8), round(vals[i], 8)] for i in range(0, len(vals), 2)]


def parse_geometry(feature: ET.Element) -> dict:
    polygons = []
    for poly in feature.iter(f"{{{NS['gml']}}}Polygon"):
        rings = []
        ext = poly.find("gml:exterior//gml:posList", NS)
        if ext is None:
            continue
        rings.append(parse_poslist(ext.text))
        for inner in poly.findall("gml:interior//gml:posList", NS):
            rings.append(parse_poslist(inner.text))
        polygons.append(rings)
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def features(root: ET.Element, kind: str) -> list[dict]:
    out = []
    for el in root.iter(f"{{{NS['CP']}}}{kind}"):
        props = {}
        for child in el:
            tag = child.tag.split("}")[1]
            if tag not in ("boundedBy", "msGeometry") and child.text:
                props[tag] = child.text.strip()
        out.append({"type": "Feature", "properties": props, "geometry": parse_geometry(el)})
    return out


def polygons_of(geom: dict) -> list:
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def meters_per_degree(lat0: float) -> tuple[float, float]:
    """WGS84/GRS80 metres per degree of longitude and latitude at lat0."""
    phi = math.radians(lat0)
    kx = 111_412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
    ky = 111_132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
    return kx, ky


def ring_area_centroid(ring: list[list[float]], lat0: float) -> tuple[float, float, float]:
    """Planar area (m2) and centroid (lon, lat) using a local equirectangular projection."""
    kx, ky = meters_per_degree(lat0)
    a = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        x1m, y1m, x2m, y2m = x1 * kx, y1 * ky, x2 * kx, y2 * ky
        cross = x1m * y2m - x2m * y1m
        a += cross
        cx += (x1m + x2m) * cross
        cy += (y1m + y2m) * cross
    a /= 2
    if a == 0:
        return 0.0, ring[0][0], ring[0][1]
    return abs(a), cx / (6 * a) / kx, cy / (6 * a) / ky


def geom_stats(geom: dict) -> dict:
    lat0 = polygons_of(geom)[0][0][0][1]
    total, wx, wy, perim = 0.0, 0.0, 0.0, 0.0
    kx, ky = meters_per_degree(lat0)
    for poly in polygons_of(geom):
        ext_a, ex, ey = ring_area_centroid(poly[0], lat0)
        holes = sum(ring_area_centroid(r, lat0)[0] for r in poly[1:])
        area = ext_a - holes
        total += area
        wx += ex * area
        wy += ey * area
        ring = poly[0]
        perim += sum(
            math.hypot((x2 - x1) * kx, (y2 - y1) * ky)
            for (x1, y1), (x2, y2) in zip(ring, ring[1:])
        )
    return {
        "area_m2": round(total),
        "area_ha": round(total / 10_000, 4),
        "perimeter_m": round(perim),
        "centroid_lat": round(wy / total, 6),
        "centroid_lon": round(wx / total, 6),
    }


def envelope(geom: dict, pad: float = 0.0005) -> list[float]:
    pts = [p for poly in polygons_of(geom) for ring in poly for p in ring]
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    return [min(lats) - pad, min(lons) - pad, max(lats) + pad, max(lons) + pad]


def find_zoning(ref: str, bbox: list[float], step: float = 0.04) -> dict | None:
    """Scan the search bbox in small tiles: the WFS silently truncates large requests."""
    lat0, lon0, lat1, lon1 = bbox
    lat = lat0
    while lat < lat1:
        lon = lon0
        while lon < lon1:
            tile = [lat, lon, min(lat + step, lat1), min(lon + step, lon1)]
            for z in features(wfs_get("CP:CadastralZoning", tile), "CadastralZoning"):
                if z["properties"].get("NATIONALCADASTRALZONINGREFERENCE") == ref:
                    return z
            lon += step
        lat += step
    return None


def fetch_parcels(bbox: list[float], step: float = 0.008) -> list[dict]:
    """Fetch parcels in tiles (the WFS rejects large bboxes) and dedupe by reference."""
    lat0, lon0, lat1, lon1 = bbox
    seen: dict[str, dict] = {}
    lat = lat0
    while lat < lat1:
        lon = lon0
        while lon < lon1:
            tile = [lat, lon, min(lat + step, lat1), min(lon + step, lon1)]
            for f in features(wfs_get("CP:CadastralParcel", tile), "CadastralParcel"):
                seen.setdefault(f["properties"].get("NATIONALCADASTRALREFERENCE", str(len(seen))), f)
            lon += step
        lat += step
    return list(seen.values())


def write_geojson(path: Path, feats: list[dict]) -> None:
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False))


def write_gpx(path: Path, parcels: list[dict]) -> None:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="murialdo-cadastre" xmlns="http://www.topografix.com/GPX/1/1">']
    for f in parcels:
        p = f["properties"]
        name = escape(p["name"])
        parts.append(f'<wpt lat="{p["centroid_lat"]}" lon="{p["centroid_lon"]}"><name>{name}</name>'
                     f'<desc>{p["area_m2"]} m2</desc></wpt>')
    for f in parcels:
        name = escape(f["properties"]["name"])
        for poly in polygons_of(f["geometry"]):
            pts = "".join(f'<trkpt lat="{lat}" lon="{lon}"/>' for lon, lat in poly[0])
            parts.append(f"<trk><name>{name} confine</name><trkseg>{pts}</trkseg></trk>")
    parts.append("</gpx>")
    path.write_text("\n".join(parts))


def write_kml(path: Path, parcels: list[dict]) -> None:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
             '<Style id="p"><LineStyle><color>ff00d7ff</color><width>3</width></LineStyle>'
             '<PolyStyle><color>4000d7ff</color></PolyStyle></Style>']
    for f in parcels:
        p = f["properties"]
        polys = []
        for poly in polygons_of(f["geometry"]):
            rings = [" ".join(f"{lon},{lat},0" for lon, lat in r) for r in poly]
            inner = "".join(f"<innerBoundaryIs><LinearRing><coordinates>{r}</coordinates></LinearRing></innerBoundaryIs>"
                            for r in rings[1:])
            polys.append(f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{rings[0]}</coordinates>"
                         f"</LinearRing></outerBoundaryIs>{inner}</Polygon>")
        geom = polys[0] if len(polys) == 1 else f"<MultiGeometry>{''.join(polys)}</MultiGeometry>"
        parts.append(f"<Placemark><name>{escape(p['name'])}</name>"
                     f"<description>{p['area_m2']} m2</description><styleUrl>#p</styleUrl>{geom}</Placemark>")
    parts.append("</Document></kml>")
    path.write_text("\n".join(parts))


def main() -> int:
    cfg = json.loads((ROOT / "config.json").read_text())
    code = cfg["codice_catastale"]
    zoning_ref = f"{code}_{int(cfg['foglio']):04d}00"
    wanted = {f"{zoning_ref}.{p}" for p in cfg["particelle"]}
    DATA.mkdir(exist_ok=True)

    print(f"Searching foglio {zoning_ref} ...")
    foglio = find_zoning(zoning_ref, cfg["search_bbox_lat_lon"])
    if foglio is None:
        print(f"Foglio {zoning_ref} not found in search bbox; widen search_bbox_lat_lon.", file=sys.stderr)
        return 1
    foglio["properties"].update(geom_stats(foglio["geometry"]))
    write_geojson(DATA / "foglio.geojson", [foglio])

    print("Downloading parcels of the foglio ...")
    parcels = fetch_parcels(envelope(foglio["geometry"]))
    in_foglio = [p for p in parcels if p["properties"].get("NATIONALCADASTRALREFERENCE", "").startswith(zoning_ref + ".")]
    write_geojson(DATA / "particelle_foglio.geojson", in_foglio)

    mine = [p for p in in_foglio if p["properties"]["NATIONALCADASTRALREFERENCE"] in wanted]
    missing = wanted - {p["properties"]["NATIONALCADASTRALREFERENCE"] for p in mine}
    if missing:
        print(f"Parcels not found: {sorted(missing)}", file=sys.stderr)
    for p in mine:
        props = p["properties"]
        props.update(geom_stats(p["geometry"]))
        props["name"] = f"{cfg['comune']} Fg.{cfg['foglio']} Part.{props['LABEL']}"
    mine.sort(key=lambda f: int(f["properties"]["LABEL"]) if f["properties"]["LABEL"].isdigit() else 0)

    write_geojson(DATA / "particelle.geojson", mine)
    write_gpx(DATA / "particelle.gpx", mine)
    write_kml(DATA / "particelle.kml", mine)

    for p in mine:
        pr = p["properties"]
        print(f"  {pr['name']}: {pr['area_m2']} m2 ({pr['area_ha']} ha), "
              f"perimetro {pr['perimeter_m']} m, centro {pr['centroid_lat']}, {pr['centroid_lon']}")
    print(f"Foglio parcels: {len(in_foglio)}. Output in {DATA.relative_to(ROOT)}/")
    return 0 if not missing else 2


if __name__ == "__main__":
    sys.exit(main())
