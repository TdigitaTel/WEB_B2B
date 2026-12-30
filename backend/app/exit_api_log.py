"""Sanitization for the persistent API call audit; never store HTTP credentials."""
import base64
import json
import re
from urllib.parse import urlsplit, urlunsplit
from .config import settings

HIDDEN_KEYS = {'authorization', 'proxy-authorization', 'password', 'passwd', 'contrasena',
               'contraseña', 'clave', 'secret', 'token', 'access_token', 'api_key', 'apikey'}
MAX_BODY = 1_000_000


def clean_text(value):
    text = str(value)
    if settings.exit_api_key:
        text = text.replace(settings.exit_api_key, '[OCULTO]')
    password = settings.exit_api_password
    if password:
        text = text.replace(password, '[OCULTO]')
        credentials = f'{settings.exit_api_username}:{password}'.encode()
        text = text.replace(base64.b64encode(credentials).decode(), '[OCULTO]')
    text = re.sub(r'(?i)(authorization|password|passwd|contrase(?:n|ñ)a|clave|access_token|api_key|token)(["\']?\s*[:=]\s*["\']?)([^\s,;"\'}<]+)', r'\1\2[OCULTO]', text)
    text = re.sub(r'(?is)(<(?:password|passwd|token|clave|authorization)>).*?(</(?:password|passwd|token|clave|authorization)>)', r'\1[OCULTO]\2', text)
    return text


def _clean_json(value):
    if isinstance(value, dict):
        return {str(k): '[OCULTO]' if str(k).lower() in HIDDEN_KEYS else _clean_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_json(item) for item in value]
    if isinstance(value, str):
        return clean_text(value)
    return value


def clean_body(value):
    if not isinstance(value, str):
        return _clean_json(value)
    try:
        value = json.dumps(_clean_json(json.loads(value)), ensure_ascii=False)
    except (ValueError, TypeError):
        value = clean_text(value)
    if len(value) > MAX_BODY:
        return value[:MAX_BODY] + '\n[Respuesta truncada por tamaño]'
    return value


def clean_url(value):
    parsed = urlsplit(value)
    host = parsed.hostname or ''
    if parsed.port:
        host += f':{parsed.port}'
    return urlunsplit((parsed.scheme, host, parsed.path, '', ''))
