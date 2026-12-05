"""Single-service deploy: the built frontend is served, API 404s stay 404s."""

import importlib

from fastapi.testclient import TestClient


def test_frontend_dist_is_served(tmp_path, monkeypatch) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "worklets").mkdir()
    (tmp_path / "index.html").write_text("<title>RozCare</title>")
    (tmp_path / "worklets" / "capture.js").write_text("// worklet")
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path))
    from app import config, main

    config.get_settings.cache_clear()
    main = importlib.reload(main)
    with TestClient(main.app) as client:
        assert "RozCare" in client.get("/call/kamla").text
        assert client.get("/worklets/capture.js").text == "// worklet"
        assert client.get("/api/nope").status_code == 404
        assert "RozCare" in client.get("/..%2f..%2fetc%2fpasswd").text
    monkeypatch.delenv("FRONTEND_DIST")
    config.get_settings.cache_clear()
    importlib.reload(main)
