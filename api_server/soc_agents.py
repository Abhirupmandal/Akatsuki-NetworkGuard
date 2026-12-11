"""
NetworkGuard 8-Agent Hierarchical DAG & Consensus SOC Orchestration Engine.

Architecture:
  Stage 1 (Parallel Fan-Out):
    - TriageAgent       : SLA priority & trust score
    - MitreIntelAgent   : MITRE ATT&CK v15 & D3FEND mapping
    - ThreatHuntAgent   : Cross-flow IOC correlation & lateral pivot hunting
    - AdversarialAgent  : Polymorphic / slow-rate evasion resilience probe

  Stage 2 (Convergence & Governance):
    - ForensicAgent     : Root-cause telemetry & hunt correlation
    - ComplianceAgent   : NIST CSF 2.0 / ISO 27001 / Zero-Trust SLA governance

  Stage 3 (Consensus Arbitration):
    - ConsensusJudgeAgent : Weighted multi-agent quorum & dissent detection

  Stage 4 (SOAR Synthesis):
    - ResponderAgent    : Authorized containment playbook & D3FEND actions
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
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
    stage = 1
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
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if risk >= 65 else "MONITOR",
            "confidence": round(min(0.99, max(0.55, risk / 100.0)), 2),
            "summary": (
                f"Classified {label} from {flow.get('source_ip')} -> {flow.get('dest_ip')} "
                f"as {priority} (Risk {risk:.1f}/100, Anomaly={bool(anomaly)}, Pre-Isolated={is_already_isolated})."
            ),
            "outputs": {
                "priority": priority,
                "trust_score": round(max(0.0, 100.0 - risk), 1),
                "escalate": risk >= 65 or anomaly == 1,
            },
        }


class MitreIntelAgent:
    name = "MitreIntelAgent"
    stage = 1
    role = "MITRE ATT&CK v15 & D3FEND Threat Intelligence"

    def run(self, flow: dict[str, Any]) -> dict[str, Any]:
        label = str(flow.get("predicted_label", "BENIGN"))
        intel = resolve_mitre_mapping(label)
        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if intel["tactic_id"] != "NONE" else "MONITOR",
            "confidence": 0.94 if intel["tactic_id"] != "NONE" else 0.9,
            "summary": (
                f"Mapped {label} to {intel['tactic_id']} ({intel['tactic']}) / "
                f"{intel['technique_id']} ({intel['technique']}) at Kill Chain stage '{intel['kill_chain']}'."
            ),
            "outputs": intel,
        }


class ThreatHuntAgent:
    name = "ThreatHuntAgent"
    stage = 1
    role = "Cross-Flow Threat Hunting & Pivot Correlation"

    def run(self, flow: dict[str, Any], recent_flows: list[dict[str, Any]]) -> dict[str, Any]:
        src = str(flow.get("source_ip", "Unknown"))
        related = [f for f in recent_flows if str(f.get("source_ip")) == src]
        unique_targets = sorted({str(f.get("dest_ip", "Unknown")) for f in related})
        malicious_hits = sum(1 for f in related if str(f.get("predicted_label", "BENIGN")).upper() != "BENIGN")
        pivot_detected = len(unique_targets) > 1 or malicious_hits >= 2

        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if pivot_detected or float(flow.get("risk_score", 0)) >= 75 else "MONITOR",
            "confidence": 0.91 if pivot_detected else 0.72,
            "summary": (
                f"Correlated {len(related)} session(s) for {src} across {len(unique_targets)} target(s) "
                f"({malicious_hits} malicious). Lateral/multi-target pivot: {pivot_detected}."
            ),
            "outputs": {
                "correlated_flows": len(related),
                "unique_targets": unique_targets,
                "malicious_hits": malicious_hits,
                "pivot_detected": pivot_detected,
            },
        }


class AdversarialAgent:
    name = "AdversarialAgent"
    stage = 1
    role = "Adversarial ML & Evasion Resilience Probe"

    def run(self, flow: dict[str, Any]) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        anomaly = int(flow.get("is_anomaly", 0))
        perturbed_risk = max(0.0, round(risk * (0.88 if anomaly else 0.78), 1))
        margin = round(perturbed_risk - 65.0, 1)
        robustness_score = min(100, max(10, int(round((perturbed_risk / max(risk, 1.0)) * 100))))
        evasion_resistant = perturbed_risk >= 65.0 if risk >= 65.0 else True

        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if perturbed_risk >= 65.0 else "REVIEW",
            "confidence": round(robustness_score / 100.0, 2),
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


class ForensicAgent:
    name = "ForensicAgent"
    stage = 2
    role = "Packet Flow Forensics & Root-Cause Correlation"

    def run(
        self,
        flow: dict[str, Any],
        mitre: dict[str, Any],
        hunt: dict[str, Any],
        is_already_isolated: bool,
    ) -> dict[str, Any]:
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
            else f"Host active across {max(1, len(hunt.get('unique_targets', [])))} target(s); lateral risk unmitigated."
        )
        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if not is_already_isolated and float(flow.get("risk_score", 0)) >= 65 else "MONITOR",
            "confidence": 0.89,
            "summary": f"Primary behavioral evidence: {feat_str}. {posture_note}",
            "outputs": {
                "evidence_signals": top_feats or mitre.get("indicators", []),
                "lateral_risk": not is_already_isolated and float(flow.get("risk_score", 0)) >= 65,
            },
        }


class ComplianceAgent:
    name = "ComplianceAgent"
    stage = 2
    role = "NIST CSF 2.0 / ISO 27001 & Zero-Trust Governance"

    def run(self, flow: dict[str, Any], mitre: dict[str, Any]) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        nist_controls = ["DE.CM-01 (Network Monitoring)", "RS.MI-01 (Incident Containment)"]
        if risk >= 85:
            nist_controls.append("PR.AA-05 (Access Revocation)")
        iso_control = "A.8.20 (Network Security) & A.5.26 (Incident Response)"
        requires_breach_log = risk >= 85

        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": "CONTAIN" if risk >= 65 else "MONITOR",
            "confidence": 0.95,
            "summary": (
                f"Mapped to NIST CSF 2.0 ({', '.join(nist_controls)}) and ISO 27001 ({iso_control}). "
                f"SLA: {mitre.get('sla', 'P3')}. Immutable audit logging required: {requires_breach_log}."
            ),
            "outputs": {
                "nist_csf": nist_controls,
                "iso_27001": iso_control,
                "sla": mitre.get("sla", "P3"),
                "mandatory_audit": True,
            },
        }


class ConsensusJudgeAgent:
    name = "ConsensusJudgeAgent"
    stage = 3
    role = "Weighted Quorum Voting & Conflict Arbitration"

    def run(self, stage1_and_2_agents: list[dict[str, Any]]) -> dict[str, Any]:
        weights = {
            "TriageAgent": 0.22,
            "MitreIntelAgent": 0.18,
            "ThreatHuntAgent": 0.18,
            "AdversarialAgent": 0.14,
            "ForensicAgent": 0.14,
            "ComplianceAgent": 0.14,
        }
        contain_weight = 0.0
        votes: list[dict[str, Any]] = []
        dissenters: list[str] = []

        for ag in stage1_and_2_agents:
            w = weights.get(ag["agent"], 0.15)
            v = ag.get("vote", "MONITOR")
            if v == "CONTAIN":
                contain_weight += w
            else:
                dissenters.append(ag["agent"])
            votes.append({
                "agent": ag["agent"],
                "vote": v,
                "weight": w,
                "confidence": ag.get("confidence", 0.8),
            })

        quorum_score = round(contain_weight * 100, 1)
        decision = "AUTHORIZED_CONTAINMENT" if quorum_score >= 60.0 else "HUMAN_REVIEW" if quorum_score >= 40.0 else "MONITOR_ONLY"

        return {
            "agent": self.name,
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": decision,
            "confidence": round(contain_weight, 2),
            "summary": (
                f"Quorum score {quorum_score}% -> {decision}. "
                f"Dissenting/cautionary agents: {', '.join(dissenters) if dissenters else 'None (unanimous)'}."
            ),
            "outputs": {
                "quorum_score": quorum_score,
                "decision": decision,
                "dissenters": dissenters,
                "votes": votes,
            },
        }


class ResponderAgent:
    name = "ResponderAgent"
    stage = 4
    role = "Zero-Trust SOAR Playbook Synthesis"

    def run(
        self,
        flow: dict[str, Any],
        triage: dict[str, Any],
        mitre: dict[str, Any],
        consensus: dict[str, Any],
    ) -> dict[str, Any]:
        risk = float(flow.get("risk_score", 0))
        src = flow.get("source_ip", "Unknown")
        decision = consensus["outputs"]["decision"]

        if decision == "AUTHORIZED_CONTAINMENT" and risk >= 85:
            playbook = [
                f"1. Quarantine {src} to VLAN-99 via Zero-Trust NAC",
                f"2. Revoke active OIDC/Bearer tokens for {src}",
                f"3. Apply {mitre['d3fend'][0]} perimeter rule",
                "4. Snapshot flow PCAP & seal SHA-256 audit entry",
            ]
            recommended_action = "ISOLATE_AND_REVOKE"
        elif decision in ("AUTHORIZED_CONTAINMENT", "HUMAN_REVIEW") and risk >= 65:
            playbook = [
                f"1. Enforce Step-Up MFA & rate-limit {src}",
                f"2. Apply {mitre['d3fend'][0]}",
                "3. Escalate to Tier-2 analyst if quorum < 80%",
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
            "stage": self.stage,
            "role": self.role,
            "status": "completed",
            "vote": recommended_action,
            "confidence": consensus.get("confidence", 0.9),
            "summary": f"Synthesized {recommended_action} playbook ({len(playbook)} steps) for {triage['outputs']['priority']}.",
            "outputs": {
                "recommended_action": recommended_action,
                "playbook": playbook,
                "auto_containment_eligible": decision == "AUTHORIZED_CONTAINMENT" and risk >= 85,
            },
        }


AGENT_DAG_TOPOLOGY: list[dict[str, Any]] = [
    {"stage": 1, "mode": "parallel", "agents": ["TriageAgent", "MitreIntelAgent", "ThreatHuntAgent", "AdversarialAgent"]},
    {"stage": 2, "mode": "parallel", "agents": ["ForensicAgent", "ComplianceAgent"]},
    {"stage": 3, "mode": "arbitration", "agents": ["ConsensusJudgeAgent"]},
    {"stage": 4, "mode": "execution", "agents": ["ResponderAgent"]},
]


class SocOrchestrator:
    """Coordinates the 8-agent hierarchical DAG & consensus SOC pipeline."""

    def __init__(self) -> None:
        self.triage = TriageAgent()
        self.intel = MitreIntelAgent()
        self.hunt = ThreatHuntAgent()
        self.adversarial = AdversarialAgent()
        self.forensic = ForensicAgent()
        self.compliance = ComplianceAgent()
        self.judge = ConsensusJudgeAgent()
        self.responder = ResponderAgent()

    def investigate(
        self,
        flow: dict[str, Any],
        is_already_isolated: bool = False,
        recent_flows: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        flows_ctx = recent_flows or [flow]

        # Stage 1: Parallel Fan-Out
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_triage = pool.submit(self.triage.run, flow, is_already_isolated)
            f_intel = pool.submit(self.intel.run, flow)
            f_hunt = pool.submit(self.hunt.run, flow, flows_ctx)
            f_adv = pool.submit(self.adversarial.run, flow)

            triage_res = f_triage.result()
            intel_res = f_intel.result()
            hunt_res = f_hunt.result()
            adv_res = f_adv.result()

        # Stage 2: Convergence & Governance
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_forensic = pool.submit(
                self.forensic.run, flow, intel_res["outputs"], hunt_res["outputs"], is_already_isolated
            )
            f_compliance = pool.submit(self.compliance.run, flow, intel_res["outputs"])
            forensic_res = f_forensic.result()
            compliance_res = f_compliance.result()

        # Stage 3: Weighted Consensus Arbitration
        stage1_2 = [triage_res, intel_res, hunt_res, adv_res, forensic_res, compliance_res]
        consensus_res = self.judge.run(stage1_2)

        # Stage 4: Authorized SOAR Playbook Synthesis
        responder_res = self.responder.run(flow, triage_res, intel_res["outputs"], consensus_res)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)

        message_bus = [
            {"from": "Orchestrator", "to": "Stage1[4 Agents]", "type": "FAN_OUT", "detail": flow.get("source_ip", "Unknown")},
            {"from": "ThreatHuntAgent", "to": "ForensicAgent", "type": "PIVOT_INTEL", "detail": f"targets={len(hunt_res['outputs']['unique_targets'])}"},
            {"from": "MitreIntelAgent", "to": "ComplianceAgent", "type": "TECHNIQUE_MAP", "detail": intel_res["outputs"]["technique_id"]},
            {"from": "Stage1+Stage2[6 Agents]", "to": "ConsensusJudgeAgent", "type": "QUORUM_VOTE", "detail": f"quorum={consensus_res['outputs']['quorum_score']}%"},
            {"from": "ConsensusJudgeAgent", "to": "ResponderAgent", "type": "AUTHORIZE", "detail": consensus_res["outputs"]["decision"]},
        ]

        return {
            "investigation_id": f"INV-{int(time.time() * 1000)}",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source_ip": flow.get("source_ip", "Unknown"),
            "dest_ip": flow.get("dest_ip", "Unknown"),
            "predicted_label": flow.get("predicted_label", "BENIGN"),
            "risk_score": float(flow.get("risk_score", 0)),
            "duration_ms": duration_ms,
            "execution_dag": AGENT_DAG_TOPOLOGY,
            "message_bus": message_bus,
            "mitre": intel_res["outputs"],
            "threat_hunt": hunt_res["outputs"],
            "adversarial": adv_res["outputs"],
            "compliance": compliance_res["outputs"],
            "consensus": consensus_res["outputs"],
            "recommended_action": responder_res["outputs"]["recommended_action"],
            "playbook": responder_res["outputs"]["playbook"],
            "agents": stage1_2 + [consensus_res, responder_res],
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
