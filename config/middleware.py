"""Middleware that is only installed when asked for."""
import time

STARTED = time.monotonic()


class ServerTimingMiddleware:
    """Report in a Server-Timing header how long the request took inside the application, and how long
    the process has been up. For measuring a deployment (SERVER_TIMING=1), so server time can be told
    from network time and a cold start can be recognised. Left off otherwise."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = time.perf_counter()
        response = self.get_response(request)
        app = (time.perf_counter() - started) * 1000
        uptime = (time.monotonic() - STARTED) * 1000
        response["Server-Timing"] = f"app;dur={app:.1f}, uptime;dur={uptime:.0f}"
        return response
