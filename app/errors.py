"""Étape 2 : toutes les erreurs de l'API ont EXACTEMENT la même forme :

    {"error": {"code": "ORDER_NOT_FOUND", "message": "...", "details": [{"field": "...", "message": "..."}]}}

- code    : constante stable, lisible par un programme (le front peut faire un switch dessus)
- message : phrase en français qui dit quoi corriger
- details : liste (éventuellement vide) des champs en cause
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("miamzy")


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[dict] | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []
        self.headers = headers


def error_body(code: str, message: str, details: list[dict] | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or []}}


def error_response(status_code: int, code: str, message: str, details=None, headers=None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_body(code, message, details), headers=headers)


_HTTP_CODES = {
    400: "BAD_REQUEST",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    415: "UNSUPPORTED_MEDIA_TYPE",
}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError):
        return error_response(exc.status_code, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        # JSON illisible : c'est la faute du client -> 400, jamais 500.
        if any(e.get("type") == "json_invalid" for e in errors):
            return error_response(
                400,
                "INVALID_JSON",
                "Le corps de la requête n'est pas un JSON valide. Vérifiez les virgules, guillemets et accolades.",
            )
        details = [
            {"field": ".".join(str(p) for p in e.get("loc", [])), "message": e.get("msg", "")}
            for e in errors
        ]
        return error_response(
            422, "VALIDATION_ERROR", "Certains champs sont invalides : voir 'details'.", details
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        # Ex : route inexistante (404), mauvaise méthode (405)...
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        message = "Ressource introuvable." if exc.status_code == 404 else str(exc.detail)
        return error_response(exc.status_code, code, message, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):
        # On log le détail côté serveur, on ne le renvoie JAMAIS au client (pas de fuite de stacktrace).
        logger.exception("Erreur inattendue sur %s %s", request.method, request.url.path)
        return error_response(500, "INTERNAL_ERROR", "Erreur interne. Réessayez plus tard.")
