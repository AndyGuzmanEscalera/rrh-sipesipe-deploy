"""RRHH browser facade; Correspondencia issues and revokes the tokens."""
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from app.core.config import get_settings
from app.core.security import make_client
from app.external.correspondencia.errors import CorrespondenciaError

router = APIRouter(prefix='/auth', tags=['delegated-session'])
BrowserSlot = Annotated[str, Path(min_length=32, max_length=32, pattern=r'^[0-9a-f]{32}$')]


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: SecretStr


def relay(operation, request, client, payload=None, *, slot=None):
    settings = get_settings()
    name = settings.session_cookie_name
    path = settings.session_cookie_path
    if slot is not None:
        name += '_tab'
        path = f'{path.rstrip("/")}/tab/{slot}'
    cookie_options = dict(path=path, httponly=True,
                          secure=settings.session_cookie_secure, samesite=settings.session_cookie_samesite)
    no_cache = {'Cache-Control': 'no-store'}
    refresh = request.cookies.get(name)

    if operation == 'refresh' and not refresh:
        response = JSONResponse({'detail': {'code': 'authentication_required', 'message': 'Sesión no disponible.'}},
                                status_code=401, headers=no_cache)
        response.delete_cookie(name, **cookie_options)
        return response
    try:
        data, cookie = client.auth_request(operation, payload=payload, refresh_token=refresh,
                                           cookie_name=settings.correspondencia_refresh_cookie_name)
    except CorrespondenciaError as exc:
        response = JSONResponse({'detail': {'code': exc.code, 'message': 'No se pudo completar la sesión con Correspondencia.'}},
                                status_code=exc.status, headers=no_cache)
        if (operation == 'refresh' and exc.status in {401, 403}) or operation == 'logout':
            response.delete_cookie(name, **cookie_options)
        return response
    if operation == 'logout':
        response = Response(status_code=204, headers=no_cache)
        response.delete_cookie(name, **cookie_options)
        return response
    response = JSONResponse(data, headers=no_cache)
    response.set_cookie(name, cookie['value'], max_age=cookie['max_age'], expires=cookie['expires'],
                        **cookie_options)
    return response


def login_payload(payload):
    return {'username': payload.username, 'password': payload.password.get_secret_value()}


@router.post('/login')
def login(payload: LoginInput, request: Request, client=Depends(make_client)):
    return relay('login', request, client, login_payload(payload))


@router.post('/refresh')
def refresh(request: Request, client=Depends(make_client)):
    return relay('refresh', request, client)


@router.post('/logout', status_code=204)
def logout(request: Request, client=Depends(make_client)):
    return relay('logout', request, client)


@router.post('/tab/{slot}/login')
def browser_login(slot: BrowserSlot, payload: LoginInput, request: Request, client=Depends(make_client)):
    return relay('login', request, client, login_payload(payload), slot=slot)


@router.post('/tab/{slot}/refresh')
def browser_refresh(slot: BrowserSlot, request: Request, client=Depends(make_client)):
    return relay('refresh', request, client, slot=slot)


@router.post('/tab/{slot}/logout', status_code=204)
def browser_logout(slot: BrowserSlot, request: Request, client=Depends(make_client)):
    return relay('logout', request, client, slot=slot)
