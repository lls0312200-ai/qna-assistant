"""Server-side access control for the administrator workspace."""

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse


def register_admin_page(app, session, index_file):
    @app.get('/admin', include_in_schema=False)
    def admin_page(request: Request):
        user = session(request)
        if not user:
            return RedirectResponse('/?next=admin', status_code=303)
        if user['role'] != 'admin':
            raise HTTPException(403, '관리자만 사용할 수 있습니다.')
        response = FileResponse(index_file)
        response.headers['Cache-Control'] = 'no-store'
        return response
