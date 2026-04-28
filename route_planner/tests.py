from unittest.mock import patch
from django.test import TestCase
from rest_framework.test import APIClient

MOCK_ROUTE = {
    "start": "Chicago, IL", "finish": "Dallas, TX",
    "start_coords": [41.8781, -87.6298],
    "finish_coords": [32.7767, -96.7970],
    "distance_miles": 921.0, "duration_hours": 13.5,
    "waypoints": [(41.87, -87.62), (39.0, -90.0), (35.0, -94.0), (32.77, -96.79)],
    "encoded_polyline": "_test_",
}
MOCK_FUEL = {
    "stops": [{"name": "TEST", "address": "IL", "lat": 39.78, "lon": -89.65,
               "price_per_gallon": 3.10, "mile_mark": 200.0}],
    "gallons_used": 92.1, "total_fuel_cost_usd": 285.51, "avg_price_per_gallon": 3.10,
}

class RoutePlannerViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_missing_start(self):
        resp = self.client.post("/api/route/", {"finish": "Dallas, TX"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_missing_finish(self):
        resp = self.client.post("/api/route/", {"start": "Chicago, IL"}, format="json")
        self.assertEqual(resp.status_code, 400)

    @patch("route_planner.views.get_route", return_value=MOCK_ROUTE)
    @patch("route_planner.views.plan_fuel_stops", return_value=MOCK_FUEL)
    def test_successful_route(self, mock_fuel, mock_route):
        resp = self.client.post("/api/route/", {"start": "Chicago, IL", "finish": "Dallas, TX"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("route", resp.data)
        self.assertIn("fuel", resp.data)
        self.assertIn("map_url", resp.data)

    @patch("route_planner.views.get_route", side_effect=ValueError("Could not geocode"))
    def test_geocode_failure(self, mock_route):
        resp = self.client.post("/api/route/", {"start": "Nowhere", "finish": "Somewhere"}, format="json")
        self.assertEqual(resp.status_code, 400)

class FuelServiceUnitTests(TestCase):
    def test_haversine_known_distance(self):
        from route_planner.fuel_service import _haversine
        d = _haversine(40.7128, -74.0060, 34.0522, -118.2437)
        self.assertAlmostEqual(d, 2450, delta=50)

    def test_plan_empty_nearby(self):
        from route_planner.fuel_service import plan_fuel_stops
        with patch("route_planner.fuel_service.stations_near_route") as mock_nearby:
            import pandas as pd
            mock_nearby.return_value = pd.DataFrame()
            result = plan_fuel_stops([(0, 0), (1, 1)], 100.0)
        self.assertEqual(result["stops"], [])
