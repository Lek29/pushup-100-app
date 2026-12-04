from httpx import ASGITransport, AsyncClient

from app.main import app


class _Conn:
    def __init__(self):
        self.statements: list[str] = []

    async def execute(self, stmt):
        self.statements.append(str(stmt))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class _Down:
    async def __aenter__(self):
        raise ConnectionError("down")

    async def __aexit__(self, *_exc):
        return False


class _Engine:
    def __init__(self, conn):
        self._conn = conn

    def connect(self):
        return self._conn


async def test_health_selects_one(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr("app.db.engine.engine", _Engine(conn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
    assert conn.statements == ["SELECT 1"]


async def test_health_db_down(monkeypatch):
    monkeypatch.setattr("app.db.engine.engine", _Engine(_Down()))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "error"}
