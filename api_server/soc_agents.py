"""
NetworkGuard Multi-Agent SOC Orchestration & MITRE ATT&CK Engine.

Implements a 4-stage autonomous SOC pipeline:
  1. TriageAgent      - Evaluates severity, SLA tier, and anomaly priority.
  2. MitreIntelAgent  - Maps threats to MITRE ATT&CK v15 Tactics/Techniques & D3FEND.
  3. ForensicAgent    - Correlates telemetry features and historical IOCs.
  4. ResponderAgent   - Synthesizes Zero-Trust SOAR containment playbooks.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any


MITRE_ATTACK_KB: dict[str, dict[str, Any]] = {
    "DDoS": {
        "tactic_id": "TA0040",
        "tactic": "Impact",
        "technique_id": "T1498.001",
        "technique": "Network Denial of Service: Direct Network Flood",
        "kill_chain": "Actions on Objectives",
        "data_source": "Network Traffic: Network Traffic Flow",
        "d3fend": ["D3-NI (Network Isolation)", "D3-ITF (Inbound Traffic Filtering)"],
        "indicators": ["High SYN Flag Count", "Extreme Flow Packets/s", "Short Flow IAT Mean"],
        "sla": "P1 - Critical (15m)",
    },
    "PortScan": {
        "tactic_id": "TA0043",
        "tactic": "Reconnaissance",
        "technique_id": "T1046",
        "technique": "Network Service Discovery",
        "kill_chain": "Reconnaissance",
        "data_source": "Network Traffic: Network Connection Creation",
        "d3fend": ["D3-NTF (Network Traffic Filtering)", "D3-PTF (Port Traffic Filtering)"],
        "indicators": ["Rapid multi-port SYN probes", "Low bytes per packet", "Zero/short payload"],
        "sla": "P3 - Medium (4h)",
    },
    "BruteForce": {
        "tactic_id": "TA0006",
        "tactic": "Credential Access",
        "technique_id": "T1110.001",
        "technique": "Brute Force: Password Guessing",
        "kill_chain": "Exploitation",
        "data_source": "Application Log: Application Log Content / Network Flow",
        "d3fend": ["D3-AL (Account Locking)", "D3-MFA (Multi-factor Authentication)"],
        "indicators": ["Repeated auth-port connections", "Uniform packet length", "Burst Fwd IAT"],
        "sla": "P2 - High (1h)",
    },
    "Botnet": {
        "tactic_id": "TA0011",
        "tactic": "Command and Control",
        "technique_id": "T1071.001",
        "technique": "Application Layer Protocol: Web Protocols",
        "kill_chain": "Command & Control",
        "data_source": "Network Traffic: Network Traffic Content",
        "d3fend": ["D3-DNSAL (DNS Allowlisting)", "D3-NI (Network Isolation)"],
        "indicators": ["Periodic C2 beaconing IAT", "Anomalous outbound byte ratio"],
        "sla": "P1 - Critical (15m)",
    },
    "WebAttack": {
        "tactic_id": "TA0001",
        "tactic": "Initial Access",
        "technique_id": "T1190",
        "technique": "Exploit Public-Facing Application",
        "kill_chain": "Delivery / Exploitation",
        "data_source": "Application Log / Network Traffic: Network Traffic Content",
        "d3fend": ["D3-WAF (Web Application Firewall)", "D3-IV (Input Validation)"],
        "indicators": ["Elevated Fwd Header Length", "Anomalous HTTP payload std"],
        "sla": "P2 - High (1h)",
    },
    "Infiltration": {
        "tactic_id": "TA0008",
        "tactic": "Lateral Movement",
        "technique_id": "T1021",
        "technique": "Remote Services",
        "kill_chain": "Lateral Movement",
        "data_source": "Network Traffic: Network Connection Creation",
        "d3fend": ["D3-NI (Network Isolation)", "D3-ZTA (Zero Trust Microsegmentation)"],
        "indicators": ["East-west internal IP pivot", "DBSCAN behavioral outlier"],
        "sla": "P1 - Critical (15m)",
    },
    "BENIGN": {
        "tactic_id": "NONE",
        "tactic": "Baseline Normalcy",
        "technique_id": "NONE",
        "technique": "Verified Legitimate Traffic",
        "kill_chain": "N/A",
        "data_source": "Network Traffic: Network Flow",
        "d3fend": ["D3-ZTA (Continuous Trust Verification)"],
        "indicators": ["Within baseline flow distribution"],
        "sla": "P4 - Informational",
    },
}


def resolve_mitre_mapping(label: str) -> dict[str, Any]:
    norm = str(label).lower()
    if "ddos" in norm or "dos" in norm:
        return MITRE_ATTACK_KB["DDoS"]
    if "portscan" in norm or "scan" in norm:
        return MITRE_ATTACK_KB["PortScan"]
    if "brute" in norm or "patator" in norm:
        return MITRE_ATTACK_KB["BruteForce"]
    if "bot" in norm:
        return MITRE_ATTACK_KB["Botnet"]
    if "web" in norm or "xss" in norm or "sql" in norm:
        return MITRE_ATTACK_KB["WebAttack"]
    if "infiltration" in norm:
        return MITRE_ATTACK_KB["Infiltration"]
    return MITRE_ATTACK_KB["BENIGN"]


class TriageAgent:
    name = "TriageAgent"
    role = "Tier-1 Alert Prioritization & SLA Routing"

    def run(self, flow: dict[str, Any], is_already_isolated: bool) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        severity = int(flow.get("severity", 1))
        anomaly = int(flow.get("is_anomaly", 0))
        label = str(flow.get("predicted_label", "BENIGN"))

        if risk >= 85 or severity >= 5:
            priority = "P1-CRITICAL"
        elif risk >= 65 or severity == 4:
            priority = "P2-HIGH"
        elif risk >= 40 or severity == 3:
            priority = "P3-MEDIUM"
        else:
            priority = "P4-LOW"

        return {
            "agent": self.name,
            "role": self.role,
            "status": "completed",
            "summary": (
                f"Classified {label} from {flow.get('source_ip')} -> {flow.get('dest_ip')} "
                f"as {priority} (Risk {risk:.1f}/100, Anomaly={bool(anomaly)}, "
                f"Pre-Isolated={is_already_isolated})."
            ),
            "outputs": {
                "priority": priority,
                "trust_score": round(max(0.0, 100.0 - risk), 1),
                "escalate": risk >= 65 or anomaly == 1,
            },
        }


class MitreIntelAgent:
    name = "MitreIntelAgent"
    role = "MITRE ATT&CK v15 & D3FEND Threat Intelligence"

    def run(self, flow: dict[str, Any]) -> dict[str, Any]:
        label = str(flow.get("predicted_label", "BENIGN"))
        intel = resolve_mitre_mapping(label)
        return {
            "agent": self.name,
            "role": self.role,
            "status": "completed",
            "summary": (
                f"Mapped {label} to {intel['tactic_id']} ({intel['tactic']}) / "
                f"{intel['technique_id']} ({intel['technique']}) at Kill Chain stage '{intel['kill_chain']}'."
            ),
            "outputs": intel,
        }


class ForensicAgent:
    name = "ForensicAgent"
    role = "Packet Flow Forensics & Root-Cause Correlation"

    def run(self, flow: dict[str, Any], mitre: dict[str, Any], is_already_isolated: bool) -> dict[str, Any]:
        features = flow.get("features") or []
        top_feats = [
            f"{f.get('name')} ({round(float(f.get('importance', 0)) * 100)}%)"
            for f in features[:3]
            if isinstance(f, dict)
        ]
        feat_str = ", ".join(top_feats) if top_feats else ", ".join(mitre.get("indicators", []))
        posture_note = (
            "Host is currently quarantined in VLAN-99."
            if is_already_isolated
            else "Host remains active on network segment; lateral movement risk unmitigated."
        )
        return {
            "agent": self.name,
            "role": self.role,
            "status": "completed",
            "summary": f"Primary behavioral evidence: {feat_str}. {posture_note}",
            "outputs": {
                "evidence_signals": top_feats or mitre.get("indicators", []),
                "lateral_risk": not is_already_isolated and float(flow.get("risk_score", 0)) >= 65,
            },
        }


class AdversarialAgent:
    name = "AdversarialAgent"
    role = "Adversarial ML & Evasion Resilience Probe"

    def run(self, flow: dict[str, Any]) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        anomaly = int(flow.get("is_anomaly", 0))
        # Simulate slow-rate / packet-padding evasion perturbation (-15% to -25% feature drift)
        perturbed_risk = max(0.0, round(risk * (0.88 if anomaly else 0.78), 1))
        margin = round(perturbed_risk - 65.0, 1)
        robustness_score = min(100, max(10, int(round((perturbed_risk / max(risk, 1.0)) * 100))))
        evasion_resistant = perturbed_risk >= 65.0 if risk >= 65.0 else True

        return {
            "agent": self.name,
            "role": self.role,
            "status": "completed",
            "summary": (
                f"Simulated ±20% polymorphic IAT/padding evasion: risk shifted {risk:.1f} -> {perturbed_risk:.1f}. "
                f"Robustness {robustness_score}% ({'RESISTANT' if evasion_resistant else 'EVASION-SENSITIVE'})."
            ),
            "outputs": {
                "robustness_score": robustness_score,
                "perturbed_risk_score": perturbed_risk,
                "decision_margin": margin,
                "evasion_resistant": evasion_resistant,
            },
        }


class ResponderAgent:
    name = "ResponderAgent"
    role = "Zero-Trust SOAR Playbook Synthesis"

    def run(self, flow: dict[str, Any], triage: dict[str, Any], mitre: dict[str, Any]) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        src = flow.get("source_ip", "Unknown")
        if risk >= 85:
            playbook = [
                f"1. Quarantine {src} to VLAN-99 via Zero-Trust NAC",
                f"2. Revoke active OIDC/Bearer tokens for {src}",
                f"3. Apply {mitre['d3fend'][0]} perimeter rule",
                "4. Snapshot flow PCAP & open P1 incident ticket",
            ]
            recommended_action = "ISOLATE_AND_REVOKE"
        elif risk >= 65:
            playbook = [
                f"1. Enforce Step-Up MFA & rate-limit {src}",
                f"2. Apply {mitre['d3fend'][0]}",
                "3. Monitor east-west traffic for 30m",
            ]
            recommended_action = "STEP_UP_MFA_AND_CONTAIN"
        else:
            playbook = [
                f"1. Log telemetry for {src} under continuous verification",
                "2. No automated containment required",
            ]
            recommended_action = "MONITOR"

        return {
            "agent": self.name,
            "role": self.role,
            "status": "completed",
            "summary": f"Synthesized {recommended_action} playbook ({len(playbook)} steps) for {triage['outputs']['priority']}.",
            "outputs": {
                "recommended_action": recommended_action,
                "playbook": playbook,
                "auto_containment_eligible": risk >= 85,
            },
        }


class SocOrchestrator:
    """Coordinates the 5-agent SOC pipeline for an alert/flow."""

    def __init__(self) -> None:
        self.triage = TriageAgent()
        self.intel = MitreIntelAgent()
        self.forensic = ForensicAgent()
        self.adversarial = AdversarialAgent()
        self.responder = ResponderAgent()

    def investigate(self, flow: dict[str, Any], is_already_isolated: bool = False) -> dict[str, Any]:
        started = time.perf_counter()
        triage_res = self.triage.run(flow, is_already_isolated)
        intel_res = self.intel.run(flow)
        forensic_res = self.forensic.run(flow, intel_res["outputs"], is_already_isolated)
        adv_res = self.adversarial.run(flow)
        responder_res = self.responder.run(flow, triage_res, intel_res["outputs"])
        duration_ms = round((time.perf_counter() - started) * 1000, 2)

        return {
            "investigation_id": f"INV-{int(time.time() * 1000)}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source_ip": flow.get("source_ip", "Unknown"),
            "dest_ip": flow.get("dest_ip", "Unknown"),
            "predicted_label": flow.get("predicted_label", "BENIGN"),
            "risk_score": float(flow.get("risk_score", 0)),
            "duration_ms": duration_ms,
            "mitre": intel_res["outputs"],
            "adversarial": adv_res["outputs"],
            "recommended_action": responder_res["outputs"]["recommended_action"],
            "playbook": responder_res["outputs"]["playbook"],
            "agents": [triage_res, intel_res, forensic_res, adv_res, responder_res],
        }


DEVSECOPS_PILLARS: list[dict[str, str]] = [
    {"id": "01", "name": "SAST", "tool": "Bandit + TypeScript Strict", "scope": "Python API/ML & React AST static analysis", "status": "enforced"},
    {"id": "02", "name": "SCA", "tool": "pip-audit + npm audit", "scope": "Third-party dependency CVE scanning", "status": "enforced"},
    {"id": "03", "name": "Secret Scanning", "tool": "Gitleaks", "scope": "Git history & commit credential leak prevention", "status": "enforced"},
    {"id": "04", "name": "Container Security", "tool": "Trivy Image Scan", "scope": "OS & library CVE scanning on Docker images", "status": "enforced"},
    {"id": "05", "name": "IaC Security", "tool": "Trivy Config / Checkov", "scope": "Dockerfile & docker-compose misconfiguration checks", "status": "enforced"},
    {"id": "06", "name": "SBOM Generation", "tool": "Anchore Syft", "scope": "CycloneDX software bill of materials artifacts", "status": "enforced"},
    {"id": "07", "name": "DAST", "tool": "Automated API Security Probe", "scope": "Live auth-bypass (401) & header verification", "status": "enforced"},
    {"id": "08", "name": "Runtime Hardening", "tool": "SecurityHeadersMiddleware + Non-Root Containers", "scope": "CSP, HSTS, X-Frame-Options, least-privilege UID", "status": "enforced"},
    {"id": "09", "name": "Immutable Audit Chain", "tool": "SHA-256 Hash-Chained SQLite Ledger", "scope": "Tamper-evident SOC action & auth logging", "status": "enforced"},
    {"id": "10", "name": "Policy-as-Code", "tool": "CI Security Gate & SECURITY.md", "scope": "Automated compliance checks on every PR", "status": "enforced"},
]
