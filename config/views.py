"""Small project-wide views (8L)."""

from django.db import Error as DatabaseError
from django.db import connection
from django.http import JsonResponse


def health(request):
    """Is the app up, and can it reach the database?

    For the host's checker and uptime monitors: no login, no data, only a
    status. 503 tells them not to send visitors here until it is "ok" again.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "database unavailable"}, status=503)
    return JsonResponse({"status": "ok"})
