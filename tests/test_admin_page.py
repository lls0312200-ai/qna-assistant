"""The administrator entry must enforce a real authenticated administrator role."""

from contextlib import closing

from fastapi.testclient import TestClient

from test_app import pair, post  # noqa: F401


def test_admin_entry_rejects_anonymous_staff_and_expired_sessions(pair):
    client, runtime = pair
    with TestClient(client.app) as anonymous:
        response = anonymous.get('/admin', follow_redirects=False)
        assert response.status_code == 303
        assert response.headers['location'] == '/?next=admin'
    response = client.get('/admin')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert '<!doctype html>' in response.text.lower()
    post(client, '/users', {'username': 'staff', 'password': 'staff-password-123', 'role': 'cs'})
    with TestClient(client.app) as staff:
        post(staff, '/login', {'username': 'staff', 'password': 'staff-password-123'})
        assert staff.get('/admin').status_code == 403
        assert staff.get('/api/users').status_code == 403
    with closing(runtime.engine.connect()) as db, db:
        db.execute('UPDATE sessions SET expires=0')
    assert client.get('/admin', follow_redirects=False).status_code == 303
