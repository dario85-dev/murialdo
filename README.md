# Boschi Murialdo

Mappa interattiva di due particelle boschive a Murialdo (SV), **foglio 25, particelle 117 e 179**
(codice catastale comune `F813`).

| Particella | Superficie | Perimetro | Centro (lat, lon) |
|---|---|---|---|
| 117 | ~7.366 m² (0,74 ha) | ~375 m | 44.294009, 8.104013 |
| 179 | ~13.469 m² (1,35 ha) | ~606 m | 44.293227, 8.103540 |

Superfici calcolate dalla geometria della mappa catastale, non dalla visura.

## Uso

```bash
python3 -m http.server 8765
```

Poi apri <http://localhost:8765>. La mappa offre:

- satellite, topografica e OSM come basi; rilievo (hillshade) sovrapponibile;
- poligoni delle due particelle con superficie, coordinate e link al navigatore;
- altre particelle del foglio, limite del foglio e WMS ufficiale del Catasto;
- **Misura**: distanza (📏) e area con perimetro (⬠) cliccando sulla mappa; doppio clic, Invio o
  di nuovo il pulsante per finire, ↶ (o Backspace) annulla l'ultimo punto, ✕ cancella.
  Con il GPS attivo, **+ GPS** aggiunge la posizione attuale: utile per rilevare un'area camminando;
- **Dove sono**: posizione GPS e distanza dalle particelle (serve HTTPS o localhost);
- download di GPX/KML per app da campo (OsmAnd, Locus, Google Earth, Avenza…).

## Aggiornare i dati

Modifica `config.json` (comune, foglio, particelle) e lancia:

```bash
python3 scripts/fetch_cadastre.py
```

Lo script usa solo la libreria standard Python e il WFS INSPIRE dell'Agenzia delle Entrate.
Il server rifiuta o tronca richieste su aree ampie, quindi la ricerca procede a tasselli.

Output in `data/`:

- `particelle.geojson|gpx|kml` – le particelle richieste con superficie e centroide;
- `particelle_foglio.geojson` – tutte le particelle del foglio;
- `foglio.geojson` – limite del foglio.

## Note

- Dati catastali © Agenzia delle Entrate, licenza CC-BY 4.0. La cartografia catastale è indicativa:
  non ha valore legale per i confini, e lo scarto sul terreno può arrivare a vari metri.
- Il WMS catastale non supporta EPSG:3857: il viewer chiede ogni tassello in EPSG:6706 (lat/lon).
