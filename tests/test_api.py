import os
import sys
import tempfile
import importlib
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_networkguard.db"
    monkeypatch.setenv("NETWORKGUARD_DB_PATH", str(db_file))
    monkeypatch.setenv("USE_MOCK_DATA", "true")

    api_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "api_server"))
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)

    import main as api_main
    importlib.reload(api_main)
    api_main._init_db()

    with TestClient(api_main.app) as test_client:
        yield test_client, api_main


def test_health_endpoint_reports_simulation_mode(client):
    test_client, _ = client
    res = test_client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["mode"] == "mock"
    assert body["simulation"] is True


def test_protected_endpoints_require_bearer_token(client):
    test_client, _ = client
    res_block = test_client.post(
        "/api/mitigate/block",
        json={"source_ip": "10.0.0.5", "predicted_label": "DDoS", "risk_score": 90.0},
    )
    assert res_block.status_code == 401

    res_bench = test_client.post("/api/benchmarks/run", json={"rows": 100000})
    assert res_bench.status_code == 401

    res_recal = test_client.post("/api/validation/recalibrate")
    assert res_recal.status_code == 401


def test_signup_login_pbkdf2_and_logout_revocation(client):
    test_client, api_main = client

    signup_res = test_client.post(
        "/api/auth/signup",
        json={"username": "analyst1", "password": "strongpassword123"},
    )
    assert signup_res.status_code == 200
    token = signup_res.json()["token"]
    assert token

    # Verify stored password uses salted PBKDF2, not plaintext or raw sha256
    conn = api_main._get_db()
    row = conn.execute("SELECT password_hash FROM users WHERE username = 'analyst1'").fetchone()
    conn.close()
    assert row["password_hash"].startswith("pbkdf2_sha256$")

    # Token works on protected endpoint
    bench_res = test_client.post(
        "/api/benchmarks/run",
        json={"rows": 100000},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert bench_res.status_code == 200

    # Logout invalidates token
    logout_res = test_client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert logout_res.status_code == 200

    after_logout = test_client.post(
        "/api/benchmarks/run",
        json={"rows": 100000},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert after_logout.status_code == 401

    # Wrong password rejected
    bad_login = test_client.post(
        "/api/auth/login",
        json={"username": "analyst1", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401


def test_soar_block_and_unblock_persistence(client):
    test_client, _ = client
    login_res = test_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "networkguard2026"},
    )
    assert login_res.status_code == 200
    headers = {"Authorization": f"Bearer {login_res.json()['token']}"}

    # Post a live flow and block its IP
    flow_payload = {
        "timestamp": "2026-12-11T08:00:00Z",
        "source_ip": "198.51.100.42",
        "dest_ip": "10.0.0.1",
        "predicted_label": "DDoS",
        "severity": 5,
        "is_anomaly": 1,
        "risk_score": 95.0,
        "recommended_action": "REVOKE",
        "status": "Open",
    }
    assert test_client.post("/api/flows", json=flow_payload).status_code == 200

    block_res = test_client.post(
        "/api/mitigate/block",
        json={"source_ip": "198.51.100.42", "predicted_label": "DDoS", "risk_score": 95.0},
        headers=headers,
    )
    assert block_res.status_code == 200

    # Flows endpoint reflects persisted Isolated status
    flows = test_client.get("/api/flows?limit=10").json()
    matched = [f for f in flows if f["source_ip"] == "198.51.100.42"]
    assert matched and matched[0]["status"] == "Isolated"

    # Unblock releases host
    unblock_res = test_client.post(
        "/api/mitigate/unblock",
        json={"source_ip": "198.51.100.42"},
        headers=headers,
    )
    assert unblock_res.status_code == 200

    mitigations = test_client.get("/api/mitigations").json()["blocked_ips"]
    assert all(m["source_ip"] != "198.51.100.42" for m in mitigations)


def test_multi_agent_orchestration_mitre_headers_and_audit_chain(client):
    test_client, _ = client

    # Security headers present
    health = test_client.get("/api/health")
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert "default-src 'self'" in health.headers.get("content-security-policy", "")

    # Unauthenticated agent investigation blocked
    unauth = test_client.post(
        "/api/agents/investigate",
        json={"source_ip": "203.0.113.10", "predicted_label": "DDoS", "risk_score": 92.0},
    )
    assert unauth.status_code == 401

    login_res = test_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "networkguard2026"},
    )
    headers = {"Authorization": f"Bearer {login_res.json()['token']}"}

    # Agent DAG topology
    dag_res = test_client.get("/api/agents/topology")
    assert dag_res.status_code == 200
    assert dag_res.json()["total_agents"] == 8

    # Run 8-agent hierarchical DAG + consensus orchestration
    inv_res = test_client.post(
        "/api/agents/investigate",
        json={"source_ip": "203.0.113.10", "predicted_label": "DDoS", "risk_score": 92.0},
        headers=headers,
    )
    assert inv_res.status_code == 200
    inv = inv_res.json()["investigation"]
    assert len(inv["agents"]) == 8
    assert inv["consensus"]["decision"] == "AUTHORIZED_CONTAINMENT"
    assert len(inv["message_bus"]) == 5
    assert inv["mitre"]["technique_id"] == "T1498.001"
    assert inv["adversarial"]["robustness_score"] > 0
    assert "suricata_rule" in inv["rules"]
    assert "sigma_yaml" in inv["rules"]
    assert inv["recommended_action"] == "ISOLATE_AND_REVOKE"

    # Attack Graph & Blast Radius Simulation
    topo = test_client.get("/api/graph/topology")
    assert topo.status_code == 200
    assert "nodes" in topo.json()

    blast = test_client.post(
        "/api/graph/blast-radius",
        json={"source_ip": "192.168.1.50"},
        headers=headers,
    )
    assert blast.status_code == 200
    assert blast.json()["after_blast_radius_pct"] == 0.0

    # Detection-as-Code Rule Generator
    rule_res = test_client.post(
        "/api/rules/generate",
        json={"source_ip": "203.0.113.10", "predicted_label": "PortScan", "risk_score": 75.0},
        headers=headers,
    )
    assert rule_res.status_code == 200
    assert "T1046" in rule_res.json()["rules"]["suricata_rule"]

    # WebSocket SOC Stream
    with test_client.websocket_connect("/ws/soc-stream") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "CONNECTED"
        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["type"] == "PONG"

    # MITRE matrix & 10-pillar DevSecOps posture
    matrix = test_client.get("/api/mitre/matrix").json()["matrix"]
    assert any(m["technique_id"] == "T1498.001" for m in matrix)

    posture = test_client.get("/api/devsecops/posture").json()
    assert len(posture["pillars"]) == 10
    assert posture["audit_integrity"]["valid"] is True
    assert posture["audit_integrity"]["entries"] >= 3

    # Non-technical Client Portal Summary
    client_summary = test_client.get("/api/client/summary")
    assert client_summary.status_code == 200
    cs = client_summary.json()
    assert cs["overall_status"] in ("SAFE", "CAUTION", "AT_RISK")
    assert 0 <= cs["safety_score"] <= 100
    assert len(cs["connections"]) > 0
    assert "friendly_title" in cs["connections"][0]


def test_rbac_and_collaborative_ticket_workflow(client):
    test_client, _ = client

    # 1. Client User signs in (cannot directly block IPs -> 403, can open ticket)
    c_login = test_client.post("/api/auth/login", json={"username": "client", "password": "client2026"})
    assert c_login.status_code == 200
    c_hdr = {"Authorization": f"Bearer {c_login.json()['token']}"}

    blocked_attempt = test_client.post(
        "/api/mitigate/block",
        json={"source_ip": "198.51.100.77", "predicted_label": "DDoS", "risk_score": 91.0},
        headers=c_hdr,
    )
    assert blocked_attempt.status_code == 403

    t_res = test_client.post(
        "/api/tickets",
        json={"source_ip": "198.51.100.77", "predicted_label": "DDoS", "risk_score": 91.0},
        headers=c_hdr,
    )
    assert t_res.status_code == 200
    ticket_id = t_res.json()["ticket"]["id"]

    # 2. Tier-1 Analyst investigates via 8-Agent DAG & escalates to Admin
    a_login = test_client.post("/api/auth/login", json={"username": "analyst", "password": "analyst2026"})
    assert a_login.status_code == 200
    a_hdr = {"Authorization": f"Bearer {a_login.json()['token']}"}

    inv_t = test_client.post(f"/api/tickets/{ticket_id}/investigate", json={"escalate_to_admin": True}, headers=a_hdr)
    assert inv_t.status_code == 200
    assert inv_t.json()["ticket"]["status"] == "ESCALATED_TO_ADMIN"

    # Analyst cannot do final ticket ISOLATE (Admin only -> 403)
    analyst_isolate = test_client.post(
        f"/api/tickets/{ticket_id}/resolve",
        json={"action": "ISOLATE"},
        headers=a_hdr,
    )
    assert analyst_isolate.status_code == 403

    # 3. Tier-3 Operator (Admin) approves isolation & can manage roles
    adm_login = test_client.post("/api/auth/login", json={"username": "admin", "password": "networkguard2026"})
    adm_hdr = {"Authorization": f"Bearer {adm_login.json()['token']}"}

    res_iso = test_client.post(
        f"/api/tickets/{ticket_id}/resolve",
        json={"action": "ISOLATE", "resolution_note": "Confirmed DDoS"},
        headers=adm_hdr,
    )
    assert res_iso.status_code == 200
    assert res_iso.json()["ticket"]["status"] == "ISOLATED"

    # Client User cannot see internal usernames/roles or admin endpoints
    assert test_client.get("/api/users", headers=c_hdr).status_code == 403
    assert test_client.get("/api/audit/logs", headers=c_hdr).status_code == 403
    c_tickets = test_client.get("/api/tickets", headers=c_hdr).json()["tickets"]
    assert c_tickets[0]["assigned_analyst"] == "Security Team"
    assert c_tickets[0]["resolved_by"] == "Security Operations"

    role_upd = test_client.put("/api/users/client/role", json={"role": "Tier-1 Analyst"}, headers=adm_hdr)
    assert role_upd.status_code == 200
    assert role_upd.json()["role"] == "Tier-1 Analyst"

