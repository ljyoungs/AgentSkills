from pathlib import Path
from fastapi.responses import FileResponse

ROOT = Path(__file__).parent
LEGACY = {"Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
          "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
PORTAL = {**LEGACY, "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}


def register_site(app):
    @app.get("/", include_in_schema=False)
    def website():
        return FileResponse(ROOT / "portal.html", media_type="text/html", headers=PORTAL)

    @app.get("/legacy", include_in_schema=False)
    def legacy():
        return FileResponse(ROOT / "site.html", media_type="text/html", headers=LEGACY)

    @app.get("/portal.css", include_in_schema=False)
    def stylesheet():
        return FileResponse(ROOT / "portal.css", media_type="text/css", headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/portal.js", include_in_schema=False)
    def javascript():
        return FileResponse(ROOT / "portal.js", media_type="application/javascript", headers={"X-Content-Type-Options": "nosniff"})
