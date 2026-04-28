# Fuel Route Planner API

A Django REST API that calculates an optimal fuel stop plan for any US road trip, minimising fuel cost while ensuring the vehicle (500-mile range, 10 MPG) never runs out of fuel.

## Architecture

```
POST /api/route/
      │
      ├─► Nominatim (free, no key) ── geocodes start & finish
      ├─► OSRM public API (free, no key) ── ONE call for the full route polyline
      └─► In-memory fuel optimizer ── reads CSV, KD-nearest-corridor search
                                       selects cheapest stops, returns cost
```

**External API calls per request: 1 (OSRM route) + 2 (Nominatim geocodes) = 3 max**

All fuel data lives in memory (loaded once at startup from the OPIS CSV).  
Geocoded station coordinates are cached to `route_planner/geocode_cache.csv` so only new stations are looked up on subsequent restarts.

## Setup

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

> **First-run note:** On the first startup the app will geocode all 8 000+ fuel stations via Nominatim (rate-limited to 1 req/s — takes ~2–3 hours). Results are cached permanently. Subsequent starts load from the cache and are instant.

## API Reference

### `POST /api/route/`

**Request**
```json
{
  "start":  "Chicago, IL",
  "finish": "Dallas, TX"
}
```

**Response**
```json
{
  "route": {
    "start": "Chicago, IL",
    "finish": "Dallas, TX",
    "start_coords": [41.8781, -87.6298],
    "finish_coords": [32.7767, -96.7970],
    "distance_miles": 921.3,
    "duration_hours": 13.5,
    "encoded_polyline": "_p~iF~ps|U_ulLnnqC_mqNvxq`@..."
  },
  "fuel": {
    "stops": [
      {
        "name": "PILOT TRAVEL CENTER #456",
        "address": "I-55 Exit 72, Springfield, IL",
        "lat": 39.7817,
        "lon": -89.6501,
        "price_per_gallon": 3.079,
        "mile_mark": 198.4
      },
      {
        "name": "LOVE'S TRAVEL STOP #312",
        "address": "I-44 Exit 18, Joplin, MO",
        "lat": 37.0842,
        "lon": -94.5133,
        "price_per_gallon": 2.899,
        "mile_mark": 622.7
      }
    ],
    "gallons_used": 92.1,
    "total_fuel_cost_usd": 274.38,
    "avg_price_per_gallon": 2.979
  },
  "map_url": "https://www.openstreetmap.org/?mlat=37.33&mlon=-92.21#map=5/37.33/-92.21"
}
```

### Using the `encoded_polyline` on a map

The `encoded_polyline` is a standard Google-format encoded polyline.  
Plug it directly into **Leaflet** with the `Polyline.encoded` plugin, or **Google Maps** `google.maps.geometry.encoding.decodePath()`.

```javascript
// Leaflet + leaflet-encoded-polyline plugin
const line = L.Polyline.fromEncoded(data.route.encoded_polyline);
line.addTo(map);
```

## Fuel Stop Selection Algorithm

1. Walk the decoded route polyline step by step, tracking miles since last fill-up.
2. When remaining range ≤ 50 miles (buffer), search for the **cheapest** station in the corridor ahead (within 15 miles of the route) that is reachable before the tank runs dry.
3. Fill up at that station, reset the range, continue.
4. Total cost = `(total_miles / 10 MPG) × (average price at stop stations)`.

## Key Design Decisions

| Decision | Reason |
|---|---|
| OSRM public API | Free, no API key, handles US routing well |
| Nominatim geocoding | Free, no key; results cached to disk |
| In-memory station DB | Single CSV load at startup → sub-millisecond lookups |
| Geocode cache CSV | Avoids re-geocoding 8k+ stations on every restart |
| 15-mile corridor | Balances capturing enough stations vs noise from far-off ones |
| 50-mile buffer | Ensures there's always a station in range before running dry |

## Running Tests

```bash
python manage.py test route_planner
```

## Environment Variables (production)

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | (insecure default) | Django secret key |
| `DEBUG` | `True` | Set to `False` in prod |
| `ALLOWED_HOSTS` | `*` | Comma-separated list |
