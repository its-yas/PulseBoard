"""GET /api/dashboard  (public)

Serves the PulseBoard web page. The page and the API share the same origin,
so the browser needs no CORS rule.
"""

import pathlib

import azure.functions as func

PAGE = pathlib.Path(__file__).with_name("index.html")


def main(req: func.HttpRequest) -> func.HttpResponse:
    return func.HttpResponse(
        PAGE.read_text(encoding="utf-8"),
        mimetype="text/html",
        headers={"Cache-Control": "no-store"},
    )
