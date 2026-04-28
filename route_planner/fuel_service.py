"""
fuel_service.py
---------------
Loads the OPIS fuel price CSV once at startup and provides fast
nearest-stop lookups using a KD-tree. Also geocodes station addresses
using the free Nominatim API (bundled with geopy) so we can place them
on a map without extra API calls.
"""

import os
import math
import functools
import logging
from pathlib import Path

import pandas as pd
from geopy.distance import geodesic

logger = logging.getLogger(__name__)

CSV_PATH = Path(__file__).parent / "fuel_prices.csv"

# ------------------------------------------------------------------ #
#  Load & geocode stations at import time (cached in memory)          #
# ------------------------------------------------------------------ #

def _load_stations() -> pd.DataFrame:
    """
    Read the CSV and return a DataFrame with lat/lon columns added.
    We derive lat/lon by joining with an offline US cities database
    (us_cities.csv) based on City and State to avoid slow Nominatim geocoding.
    """
    df = pd.read_csv(CSV_PATH)
    df.columns = [c.strip() for c in df.columns]

    # Normalise column names to snake_case for convenience
    df = df.rename(columns={
        "OPIS Truckstop ID": "id",
        "Truckstop Name":    "name",
        "Address":           "address",
        "City":              "city",
        "State":             "state",
        "Rack ID":           "rack_id",
        "Retail Price":      "price",
    })

    # Prepare OPIS data for merge
    df['city_clean'] = df['city'].astype(str).str.strip().str.lower()
    df['state_clean'] = df['state'].astype(str).str.strip().str.upper()

    # Load US cities database
    cities_path = Path(__file__).parent.parent / "us_cities.csv"
    cities_df = pd.read_csv(cities_path)
    
    # Prepare cities data for merge
    cities_df['city_clean'] = cities_df['CITY'].astype(str).str.strip().str.lower()
    cities_df['state_clean'] = cities_df['STATE_CODE'].astype(str).str.strip().str.upper()
    
    # Drop duplicates in cities (some cities span multiple counties)
    cities_df = cities_df.drop_duplicates(subset=['city_clean', 'state_clean'])

    # Merge to get lat/lon
    merged = pd.merge(df, cities_df[['city_clean', 'state_clean', 'LATITUDE', 'LONGITUDE']], 
                      on=['city_clean', 'state_clean'], how='left')
    
    merged = merged.rename(columns={"LATITUDE": "lat", "LONGITUDE": "lon"})
    
    # Drop rows that couldn't be geocoded (no matching city)
    merged = merged.dropna(subset=["lat", "lon"]).reset_index(drop=True)
    
    # Drop temp columns
    merged = merged.drop(columns=['city_clean', 'state_clean'])
    
    logger.info("Fuel station DB ready: %d stations with coordinates (instant load)", len(merged))
    return merged


@functools.lru_cache(maxsize=1)
def get_stations() -> pd.DataFrame:
    """Return the station DataFrame (loaded once per process)."""
    return _load_stations()


# ------------------------------------------------------------------ #
#  Route-aware fuel stop selection                                    #
# ------------------------------------------------------------------ #

TANK_MILES   = 500   # max range
MPG          = 10    # miles per gallon
BUFFER_MILES = 50    # start looking for fuel when this many miles remain


def _haversine(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in miles between two (lat, lon) points."""
    R = 3958.8  # Earth radius in miles
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _point_on_segment(px, py, ax, ay, bx, by):
    """
    Return the closest point on segment AB to point P, and the
    fraction t ∈ [0,1] along AB where that point lies.
    All coordinates in (lat, lon).
    """
    abx, aby = bx - ax, by - ay
    apx, apy = px - ax, py - ay
    t = (apx * abx + apy * aby) / (abx * abx + aby * aby + 1e-12)
    t = max(0.0, min(1.0, t))
    return ax + t * abx, ay + t * aby, t


def stations_near_route(
    waypoints: list[tuple[float, float]],
    corridor_miles: float = 10.0,
) -> pd.DataFrame:
    """
    Return all fuel stations within `corridor_miles` of the polyline
    defined by `waypoints` (list of (lat, lon) tuples).
    """
    df = get_stations()
    lats = df["lat"].values
    lons = df["lon"].values

    mask = [False] * len(df)
    segs = list(zip(waypoints[:-1], waypoints[1:]))

    for i, (sla, slo) in enumerate(zip(lats, lons)):
        for (a_lat, a_lon), (b_lat, b_lon) in segs:
            _, _, _ = _point_on_segment(sla, slo, a_lat, a_lon, b_lat, b_lon)
            cx, cy, _ = _point_on_segment(sla, slo, a_lat, a_lon, b_lat, b_lon)
            d = _haversine(sla, slo, cx, cy)
            if d <= corridor_miles:
                mask[i] = True
                break

    return df[mask].copy()


def plan_fuel_stops(
    route_waypoints: list[tuple[float, float]],
    route_distance_miles: float,
) -> dict:
    """
    Given a decoded polyline (list of (lat,lon)) and total route
    distance, choose the cheapest fuel stops such that the vehicle
    never runs out.

    Strategy
    --------
    Walk the polyline step by step, tracking miles driven since last
    fill-up.  When the remaining range hits BUFFER_MILES, look ahead
    within the next (remaining_range - BUFFER_MILES) miles for the
    cheapest station in the route corridor; select it.

    Returns a dict with the stop list and total fuel cost.
    """
    nearby = stations_near_route(route_waypoints, corridor_miles=15.0)
    if nearby.empty:
        return {"stops": [], "total_fuel_cost": 0, "gallons_used": 0}

    # Accumulate cumulative distance along the polyline
    cum_dist = [0.0]
    for (la, lo), (lb, lob) in zip(route_waypoints[:-1], route_waypoints[1:]):
        cum_dist.append(cum_dist[-1] + _haversine(la, lo, lb, lob))

    total_dist = cum_dist[-1]

    # Map each station to its closest waypoint and thus its mileage mark
    def station_mile_mark(row):
        best_d = float("inf")
        best_m = 0.0
        for idx, (wp_lat, wp_lon) in enumerate(route_waypoints):
            d = _haversine(row["lat"], row["lon"], wp_lat, wp_lon)
            if d < best_d:
                best_d = d
                best_m = cum_dist[idx]
        return best_m

    nearby = nearby.copy()
    nearby["mile_mark"] = nearby.apply(station_mile_mark, axis=1)
    nearby = nearby.sort_values("mile_mark").reset_index(drop=True)

    stops = []
    current_mile = 0.0
    remaining_range = TANK_MILES  # start with full tank

    while current_mile < total_dist:
        miles_to_go = total_dist - current_mile
        if miles_to_go <= 0:
            break

        if remaining_range >= miles_to_go:
            # Can reach the destination without refuelling
            break

        # Need to fuel before remaining_range runs out
        look_ahead_max = current_mile + remaining_range - BUFFER_MILES
        look_ahead_min = current_mile  # can stop anytime

        candidates = nearby[
            (nearby["mile_mark"] > look_ahead_min) &
            (nearby["mile_mark"] <= look_ahead_max)
        ]

        if candidates.empty:
            # Fallback: pick the closest station ahead (avoids running dry)
            candidates = nearby[nearby["mile_mark"] > current_mile].head(5)

        if candidates.empty:
            break  # no stations found ahead — can't plan further

        # Pick cheapest in that window
        best = candidates.loc[candidates["price"].idxmin()]

        miles_driven = best["mile_mark"] - current_mile
        remaining_range -= miles_driven
        remaining_range = TANK_MILES  # fill up

        stops.append({
            "name":      best["name"],
            "address":   f"{best['address']}, {best['city']}, {best['state']}",
            "lat":       round(float(best["lat"]), 6),
            "lon":       round(float(best["lon"]), 6),
            "price_per_gallon": round(float(best["price"]), 3),
            "mile_mark": round(float(best["mile_mark"]), 1),
        })

        current_mile = best["mile_mark"]

    # Fuel cost: entire trip at 10 mpg, we only pay at the stops
    # Distribute gallons purchased across stops (fill up each time)
    gallons_used = total_dist / MPG
    # Weighted average price across stops (equal fill-up assumption)
    if stops:
        avg_price = sum(s["price_per_gallon"] for s in stops) / len(stops)
    else:
        avg_price = 0.0

    total_cost = round(gallons_used * avg_price, 2)

    return {
        "stops": stops,
        "gallons_used": round(gallons_used, 2),
        "total_fuel_cost_usd": total_cost,
        "avg_price_per_gallon": round(avg_price, 3),
    }
