"""Switch new web orders between the existing robot and EXIT's API."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from .auth import audit, require_roles
from .config import settings
from .db import get_db
from sqlalchemy import select
from .models import ExitApiCallLog, ExitApiSettings, User

router = APIRouter(prefix='/api/v1/store/exit-api-settings', tags=['Integración EXIT'])

class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool


def api_enabled(db):
    row = db.get(ExitApiSettings, 1)
    return bool(row and row.enabled)


@router.get('')
def read(user: User = Depends(require_roles('ADMIN', 'OPERADOR_TIENDA')), db=Depends(get_db)):
    return {'enabled': api_enabled(db), 'credentials_configured': bool(settings.exit_api_username and settings.exit_api_password), 'can_view_logs': user.role == 'ADMIN'}


@router.put('')
def save(data: Input, user: User = Depends(require_roles('ADMIN')), db=Depends(get_db)):
    if data.enabled and not (settings.exit_api_url and settings.exit_api_username and settings.exit_api_password):
        raise HTTPException(422, 'Configura primero las credenciales de la API EXIT en el servidor')
    row = db.get(ExitApiSettings, 1)
    if row is None:
        row = ExitApiSettings(id=1, enabled=False)
        db.add(row)
    row.enabled = data.enabled
    audit(db, user, 'EXIT_API_SETTINGS_CHANGED', 'EXIT_API_SETTINGS', '1', {'enabled': data.enabled})
    db.commit()
    return {'enabled': row.enabled, 'credentials_configured': bool(settings.exit_api_username and settings.exit_api_password), 'can_view_logs': user.role == 'ADMIN'}


@router.get('/calls')
def calls(user: User = Depends(require_roles('ADMIN')), db=Depends(get_db)):
    rows = db.scalars(select(ExitApiCallLog).order_by(ExitApiCallLog.id.desc()).limit(100)).all()
    return {'items': [{'id': row.id, 'order_number': row.order_number, 'method': row.method,
                       'url': row.url, 'request_body': row.request_body,
                       'requested_at': row.requested_at, 'response_at': row.response_at,
                       'response_status': row.response_status, 'response_body': row.response_body,
                       'state': row.state, 'error': row.error} for row in rows]}
