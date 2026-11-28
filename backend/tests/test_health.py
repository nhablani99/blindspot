from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


# The health endpoint responds 200 with status ok.
def test_health_returns_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
