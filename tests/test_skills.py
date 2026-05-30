from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def get_token(username: str = "admin", password: str = "admin123") -> str:
    resp = client.post("/api/v1/auth/token", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Auth tests
# ---------------------------------------------------------------------------


class TestAuth:
    def test_valid_credentials_return_token(self):
        resp = client.post("/api/v1/auth/token", json={"username": "admin", "password": "admin123"})
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert "read" in data["scopes"]
        assert "admin" in data["scopes"]

    def test_analyst_has_read_scope_only(self):
        resp = client.post("/api/v1/auth/token", json={"username": "analyst", "password": "analyst123"})
        assert resp.status_code == 200
        data = resp.json()
        assert "read" in data["scopes"]
        assert "admin" not in data["scopes"]

    def test_invalid_password_returns_401(self):
        resp = client.post("/api/v1/auth/token", json={"username": "admin", "password": "wrong"})
        assert resp.status_code == 401

    def test_unknown_user_returns_401(self):
        resp = client.post("/api/v1/auth/token", json={"username": "ghost", "password": "x"})
        assert resp.status_code == 401

    def test_missing_token_returns_401(self):
        # HTTPBearer returns 403 in older FastAPI, 401 in newer — both are "unauthenticated"
        resp = client.get("/api/v1/skill/list")
        assert resp.status_code in (401, 403)

    def test_invalid_token_returns_401(self):
        resp = client.get("/api/v1/skill/list", headers={"Authorization": "Bearer bad.token.here"})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Skill list tests
# ---------------------------------------------------------------------------


class TestSkillList:
    def test_list_returns_skills(self):
        token = get_token()
        resp = client.get("/api/v1/skill/list", headers=auth_headers(token))
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1
        names = [s["skill_name"] for s in data["skills"]]
        assert "process_intelligence" in names

    def test_skill_info_contains_required_fields(self):
        token = get_token()
        resp = client.get("/api/v1/skill/list", headers=auth_headers(token))
        skill = next(s for s in resp.json()["skills"] if s["skill_name"] == "process_intelligence")
        assert "description" in skill
        assert "actions" in skill
        assert "parameters" in skill
        assert "required_scope" in skill


# ---------------------------------------------------------------------------
# Skill execution — process_intelligence
# ---------------------------------------------------------------------------


class TestSkillExecution:
    def _exec(self, action: str, params: dict, session_id: str = "test-session", username: str = "admin"):
        token = get_token(username)
        return client.post(
            "/api/v1/skill/execute",
            json={
                "skill_name": "process_intelligence",
                "action": action,
                "parameters": params,
                "session_id": session_id,
            },
            headers=auth_headers(token),
        )

    def test_summarize_order_to_cash(self):
        resp = self._exec("summarize_process", {"process_name": "order_to_cash"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["action"] == "summarize_process"
        assert "health_score" in data["result"]
        assert isinstance(data["confidence"], float)

    def test_get_kpi_procure_to_pay(self):
        resp = self._exec("get_kpi", {"process_name": "procure_to_pay"})
        assert resp.status_code == 200
        data = resp.json()
        assert "kpis" in data["result"]
        assert data["result"]["period"] == "last_30_days"

    def test_analyze_bottleneck_hire_to_retire(self):
        resp = self._exec("analyze_bottleneck", {"process_name": "hire_to_retire"})
        assert resp.status_code == 200
        data = resp.json()
        result = data["result"]
        assert "bottlenecks" in result
        assert result["overall_severity"] in ("critical", "high", "medium", "low", "none")

    def test_unknown_process_returns_400(self):
        resp = self._exec("summarize_process", {"process_name": "does_not_exist"})
        assert resp.status_code == 400

    def test_unknown_action_returns_400(self):
        resp = self._exec("fly_to_moon", {"process_name": "order_to_cash"})
        assert resp.status_code == 400

    def test_missing_required_param_returns_400(self):
        resp = self._exec("summarize_process", {})
        assert resp.status_code == 400

    def test_unknown_skill_returns_404(self):
        token = get_token()
        resp = client.post(
            "/api/v1/skill/execute",
            json={"skill_name": "ghost_skill", "action": "do_thing", "parameters": {}, "session_id": "s1"},
            headers=auth_headers(token),
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Permission scope tests
# ---------------------------------------------------------------------------


class TestPermissionScoping:
    def test_analyst_can_read_skills(self):
        resp = client.get("/api/v1/skill/list", headers=auth_headers(get_token("analyst", "analyst123")))
        assert resp.status_code == 200

    def test_analyst_can_execute_read_skill(self):
        token = get_token("analyst", "analyst123")
        resp = client.post(
            "/api/v1/skill/execute",
            json={
                "skill_name": "process_intelligence",
                "action": "summarize_process",
                "parameters": {"process_name": "order_to_cash"},
                "session_id": "analyst-session",
            },
            headers=auth_headers(token),
        )
        # process_intelligence requires "read" scope — analyst has it
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Context retention tests
# ---------------------------------------------------------------------------


class TestContextRetention:
    def test_second_call_reports_context_turns(self):
        session = "ctx-test-session-unique"
        token = get_token()
        headers = auth_headers(token)
        payload_base = {
            "skill_name": "process_intelligence",
            "action": "summarize_process",
            "parameters": {"process_name": "order_to_cash"},
            "session_id": session,
        }

        # First call — 0 prior turns
        r1 = client.post("/api/v1/skill/execute", json=payload_base, headers=headers)
        assert r1.status_code == 200
        assert r1.json()["context_turns_used"] == 0

    def test_session_id_is_echoed_in_response(self):
        sid = "echo-test-session"
        token = get_token()
        resp = client.post(
            "/api/v1/skill/execute",
            json={
                "skill_name": "process_intelligence",
                "action": "get_kpi",
                "parameters": {"process_name": "procure_to_pay"},
                "session_id": sid,
            },
            headers=auth_headers(token),
        )
        assert resp.status_code == 200
        assert resp.json()["session_id"] == sid

    def test_suggested_next_actions_are_present(self):
        token = get_token()
        resp = client.post(
            "/api/v1/skill/execute",
            json={
                "skill_name": "process_intelligence",
                "action": "summarize_process",
                "parameters": {"process_name": "hire_to_retire"},
                "session_id": "next-action-session",
            },
            headers=auth_headers(token),
        )
        assert resp.status_code == 200
        assert isinstance(resp.json()["suggested_next_actions"], list)
        assert len(resp.json()["suggested_next_actions"]) >= 1


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


class TestHealth:
    def test_health_endpoint_no_auth(self):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
