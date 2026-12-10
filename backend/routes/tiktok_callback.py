"""Registered TikTok Desktop Login Kit loopback callback."""
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from backend import tiktok_auth

router = APIRouter(prefix='/api/auth', tags=['tiktok-auth'])


def _page(title, message, status_code, detail=''):
    body = f'''<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#07100f;color:#f2f7f5;font:16px system-ui,sans-serif}}
main{{max-width:560px;margin:24px;padding:28px;border:1px solid #35534a;border-radius:20px;background:#0d1918;box-shadow:0 0 40px #1de9a844}}
h1{{color:#9ff7cd;font-size:1.4rem}}p{{line-height:1.6;color:#c7d8d0}}a{{color:#9ff7cd}}small{{color:#8da99d}}</style>
<main><h1>{escape(title)}</h1><p>{escape(message)}</p>{detail}<p><small>Puedes cerrar esta pestaña y volver a AI Video Factory.</small></p></main></html>'''
    return HTMLResponse(body, status_code=status_code)


@router.get('/tiktok/callback')
def tiktok_callback(request: Request):
    states = request.query_params.getlist('state')
    codes = request.query_params.getlist('code')
    errors = request.query_params.getlist('error')
    if len(states) != 1 or len(codes) > 1 or len(errors) > 1 or (not codes and not errors):
        return _page('No se pudo conectar TikTok', 'La respuesta de TikTok no es válida. Inicia la conexión de nuevo.', 400)
    try:
        result = tiktok_auth.complete_local(states[0], codes[0] if codes else None,
                                            errors[0] if errors else None)
    except (tiktok_auth.TikTokError, ValueError):
        return _page('No se pudo conectar TikTok',
                     'La autorización no se completó. Inicia la conexión de nuevo; no se guardó ningún token.', 400)
    accounts = result.get('accounts', [])
    account = next((item for item in accounts if item.get('state') == 'connected'), None)
    name = escape(account.get('display_name') or 'Cuenta TikTok') if account else 'Cuenta TikTok'
    detail = '<p>La cuenta quedó conectada. La publicación sigue siendo manual: revisa y completa cualquier envío dentro de TikTok.</p>'
    return _page('TikTok conectado', f'{name} quedó conectada correctamente.', 200, detail)
