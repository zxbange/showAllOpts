from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.routes.accounts import require_admin
from app.services.red_bond_spread import RedBondSpread

router = APIRouter(prefix='/red-bond-spread', tags=['红利股债利差'])


def service(request: Request):
    return request.app.state.red_bond_spread


@router.get('/history')
def history(response: Response, monitor: Annotated[RedBondSpread, Depends(service)]):
    response.headers['Cache-Control'] = 'no-store'
    return monitor.history()


@router.get('/status')
def status(response: Response, monitor: Annotated[RedBondSpread, Depends(service)]):
    response.headers['Cache-Control'] = 'no-store'
    return monitor.status()


@router.post('/refresh', status_code=202, dependencies=[Depends(require_admin)])
def refresh(monitor: Annotated[RedBondSpread, Depends(service)]):
    if not monitor.refresh():
        raise HTTPException(status_code=409, detail='当前不能启动采集，请稍后重试。')
    return {'started': True}
