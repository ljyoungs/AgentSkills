from pathlib import Path
from fastapi.responses import FileResponse

def register_site(app):
    @app.get("/",include_in_schema=False)
    def website():
        return FileResponse(Path(__file__).with_name("site.html"),media_type="text/html",
            headers={"Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                     "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"})
