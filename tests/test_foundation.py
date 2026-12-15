from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings


def test_pages_and_assets():
    client = TestClient(create_app(Settings(_env_file=None, database_url="sqlite:///:memory:")))
    for path in ["/", "/mail", "/niche", "/salon"]:
        r = client.get(path)
        assert r.status_code == 200 and '<html lang="ru">' in r.text
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/style.css").status_code == 200


def test_six_marked_examples_and_no_secrets():
    client = TestClient(
        create_app(
            Settings(_env_file=None, database_url="sqlite:///:memory:", gemini_api_key="NEVER-EXPOSE-ME")
        )
    )
    r = client.get("/api/mail/examples")
    assert r.json()["is_example"] is True
    assert len(r.json()["examples"]) == 6
    assert "NEVER-EXPOSE-ME" not in r.text
    assert r.headers["cache-control"] == "no-store"


def test_large_body_rejected():
    client = TestClient(create_app(Settings(_env_file=None, database_url="sqlite:///:memory:")))
    assert client.post("/api/mail/analyze", content="x" * 70000).status_code == 413


def test_chunked_body_without_content_length_is_bounded():
    client = TestClient(create_app(Settings(_env_file=None, database_url="sqlite:///:memory:")))
    response = client.post("/api/mail/analyze", content=(b"x" * 20000 for _ in range(4)))
    assert response.status_code == 413
