"""Access sessions and administrator key management endpoints."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from backend.app.core.security import COOKIE, PREFIX


class Login(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    admin: bool = False


class KeyRequest(BaseModel):
    label: str = Field(min_length=1, max_length=80)


router = APIRouter(prefix=PREFIX)


@router.get('/session')
def read_session(request: Request):
    return request.app.state.access.public_session(request.state.session)


@router.post('/login')
def login(credentials: Login, request: Request, response: Response):
    return request.app.state.access.login(request, response, credentials.key, credentials.admin)


@router.post('/demo')
def demo(request: Request, response: Response):
    return request.app.state.access.start(request, response, 'demo')


@router.post('/logout')
def logout(request: Request, response: Response):
    access = request.app.state.access
    access.logout(request)
    response.delete_cookie(COOKIE, httponly=True, samesite='strict',
                           secure=access.secure_cookie or request.url.scheme == 'https')
    return access.public_session()


@router.get('/keys')
def list_keys(request: Request):
    return request.app.state.access.keys()


@router.post('/keys', status_code=201)
def issue_key(payload: KeyRequest, request: Request):
    label = payload.label.strip()
    if not label:
        raise HTTPException(422, 'Укажите имя сотрудника или назначение ключа.')
    return request.app.state.access.issue(label)


@router.delete('/keys/{key_id}')
def revoke_key(key_id: str, request: Request):
    if not request.app.state.access.revoke(key_id):
        raise HTTPException(404, 'Активный ключ не найден.')
    return {'ok': True}
