import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .routing_service import get_route
from .fuel_service import plan_fuel_stops

logger = logging.getLogger(__name__)


class RoutePlannerView(APIView):
    """
    POST /api/route/

    Body: { "start": "<US location>", "finish": "<US location>" }
    """

    def post(self, request):
        start  = request.data.get("start", "").strip()
        finish = request.data.get("finish", "").strip()

        if not start or not finish:
            return Response(
                {"error": "Both 'start' and 'finish' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            route_data = get_route(start, finish)
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("Routing failed")
            return Response(
                {"error": f"Routing service error: {str(e)}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        try:
            fuel_data = plan_fuel_stops(
                route_waypoints=route_data["waypoints"],
                route_distance_miles=route_data["distance_miles"],
            )
        except Exception as e:
            logger.exception("Fuel planning failed")
            return Response(
                {"error": f"Fuel planning error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        mid_lat = (route_data["start_coords"][0] + route_data["finish_coords"][0]) / 2
        mid_lon = (route_data["start_coords"][1] + route_data["finish_coords"][1]) / 2
        map_url = (
            f"https://www.openstreetmap.org/?mlat={mid_lat:.4f}"
            f"&mlon={mid_lon:.4f}#map=5/{mid_lat:.4f}/{mid_lon:.4f}"
        )

        return Response({
            "route": {
                "start":           route_data["start"],
                "finish":          route_data["finish"],
                "start_coords":    route_data["start_coords"],
                "finish_coords":   route_data["finish_coords"],
                "distance_miles":  route_data["distance_miles"],
                "duration_hours":  route_data["duration_hours"],
                "encoded_polyline": route_data["encoded_polyline"],
            },
            "fuel":    fuel_data,
            "map_url": map_url,
        })
