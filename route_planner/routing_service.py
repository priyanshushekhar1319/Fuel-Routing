"""
routing_service.py
------------------
Uses the public OSRM demo server (free, no key, USA-capable) to:
  1. Geocode start/end via Nominatim (free)
  2. Get a route (polyline + distance) with ONE API call
  3. Return the decoded polyline and distance
"""

import math
import logging
import requests
from geopy.geocoders import Nominatim
from geopy.extra.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)

_geolocator = Nominatim(user_agent="fuel_route_api_v1")
_geocode = RateLimiter(_geolocator.geocode, min_delay_seconds=1)

OSRM_BASE = "https://router.project-osrm.org/route/v1/driving"


def geocode_location(place: str) -> tuple[float, float]:
    """Return (lat, lon) for a US place string. Raises ValueError on failure."""
    loc = _geocode(f"{place}, USA", timeout=15)
    if loc is None:
        raise ValueError(f"Could not geocode location: '{place}'")
    return loc.latitude, loc.longitude


def _decode_polyline(encoded: str) -> list[tuple[float, float]]:
    """Decode a Google-style encoded polyline string into (lat, lon) pairs."""
    coords = []
    index = 0
    lat = 0
    lng = 0
    while index < len(encoded):
        shift, result = 0, 0
        while True:
            b = ord(encoded[index]) - 63
            index += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        dlat = ~(result >> 1) if (result & 1) else (result >> 1)
        lat += dlat

        shift, result = 0, 0
        while True:
            b = ord(encoded[index]) - 63
            index += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        dlng = ~(result >> 1) if (result & 1) else (result >> 1)
        lng += dlng

        coords.append((lat / 1e5, lng / 1e5))
    return coords


def get_route(start: str, finish: str) -> dict:
    """
    Geocode start & finish then call OSRM once.

    Returns:
        {
          "start_coords": [lat, lon],
          "finish_coords": [lat, lon],
          "distance_miles": float,
          "duration_hours": float,
          "waypoints": [(lat, lon), ...],   # decoded polyline
          "encoded_polyline": str,           # for client-side maps
          "osrm_geometry": str,
        }
    """
    start_lat, start_lon = geocode_location(start)
    finish_lat, finish_lon = geocode_location(finish)

    url = (
        f"{OSRM_BASE}/{start_lon},{start_lat};{finish_lon},{finish_lat}"
        f"?overview=full&geometries=polyline&steps=false"
    )

    logger.info("OSRM request: %s", url)
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    if data.get("code") != "Ok":
        raise ValueError(f"OSRM error: {data.get('message', data.get('code'))}")

    route = data["routes"][0]
    distance_meters = route["distance"]
    distance_miles  = distance_meters / 1609.344
    duration_hours  = route["duration"] / 3600

    encoded = route["geometry"]
    waypoints = _decode_polyline(encoded)

    return {
        "start":           start,
        "finish":          finish,
        "start_coords":    [start_lat, start_lon],
        "finish_coords":   [finish_lat, finish_lon],
        "distance_miles":  round(distance_miles, 1),
        "duration_hours":  round(duration_hours, 2),
        "waypoints":       waypoints,
        "encoded_polyline": encoded,
    }
