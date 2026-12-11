"""
NetworkGuard Attack Graph, Lateral Movement Blast-Radius & Detection-as-Code Engine.

- Builds a directed weighted network graph from observed flows.
- Computes multi-hop reachability (blast radius) and what-if quarantine impact.
- Synthesizes Sigma YAML and Suricata IDS rules from MITRE ATT&CK investigations.
"""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any


def build_attack_graph(flows: list[dict[str, Any]], blocked_ips: set[str]) -> dict[str, Any]:
    """Construct a directed weighted attack graph and compute per-node blast radius."""
    adj: dict[str, list[dict[str, Any]]] = defaultdict(list)
    nodes_meta: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []

    for f in flows:
        src = str(f.get("source_ip", "Unknown"))
        dst = str(f.get("dest_ip", "Unknown"))
        risk = float(f.get("risk_score", 0))
        label = str(f.get("predicted_label", "BENIGN"))
        is_threat = label.upper() != "BENIGN"

        for ip, role in ((src, "source"), (dst, "target")):
            if ip not in nodes_meta:
                nodes_meta[ip] = {
                    "id": ip,
                    "isolated": ip in blocked_ips,
                    "max_risk": 0.0,
                    "threat_count": 0,
                    "roles": set(),
                }
            nodes_meta[ip]["roles"].add(role)

        if risk > nodes_meta[src]["max_risk"]:
            nodes_meta[src]["max_risk"] = risk
        if is_threat:
            nodes_meta[src]["threat_count"] += 1

        edge = {
            "source": src,
            "target": dst,
            "label": label,
            "risk_score": risk,
            "blocked": src in blocked_ips,
        }
        edges.append(edge)
        if src not in blocked_ips:
            adj[src].append(edge)

    def reachable_from(start: str, max_hops: int = 3) -> set[str]:
        visited = {start}
        queue = deque([(start, 0)])
        while queue:
            curr, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for edge in adj.get(curr, []):
                nxt = edge["target"]
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, depth + 1))
        visited.discard(start)
        return visited

    total_nodes = max(1, len(nodes_meta) - 1)
    node_list = []
    for ip, meta in nodes_meta.items():
        reach = reachable_from(ip)
        blast_pct = round((len(reach) / total_nodes) * 100, 1)
        node_list.append({
            "id": ip,
            "isolated": meta["isolated"],
            "max_risk": round(meta["max_risk"], 1),
            "threat_count": meta["threat_count"],
            "roles": sorted(meta["roles"]),
            "reachable_targets": sorted(reach),
            "blast_radius_pct": blast_pct,
        })

    node_list.sort(key=lambda n: (n["max_risk"], len(n["reachable_targets"])), reverse=True)
    return {
        "nodes": node_list,
        "edges": edges[:60],
        "summary": {
            "total_nodes": len(node_list),
            "total_edges": len(edges),
            "isolated_nodes": len([n for n in node_list if n["isolated"]]),
            "active_pivot_risks": len([n for n in node_list if not n["isolated"] and n["max_risk"] >= 65]),
        },
    }


def simulate_quarantine_impact(
    flows: list[dict[str, Any]], blocked_ips: set[str], candidate_ip: str
) -> dict[str, Any]:
    """Compute what-if blast-radius reduction if candidate_ip is isolated."""
    before = build_attack_graph(flows, blocked_ips)
    after = build_attack_graph(flows, blocked_ips | {candidate_ip})

    before_node = next((n for n in before["nodes"] if n["id"] == candidate_ip), None)
    severed_paths = len(before_node["reachable_targets"]) if before_node else 0
    before_risk_nodes = before["summary"]["active_pivot_risks"]
    after_risk_nodes = after["summary"]["active_pivot_risks"]

    return {
        "candidate_ip": candidate_ip,
        "severed_reachable_targets": severed_paths,
        "before_blast_radius_pct": before_node["blast_radius_pct"] if before_node else 0.0,
        "after_blast_radius_pct": 0.0,
        "active_pivot_risks_before": before_risk_nodes,
        "active_pivot_risks_after": after_risk_nodes,
    }


def generate_detection_rules(
    source_ip: str,
    dest_ip: str,
    predicted_label: str,
    mitre: dict[str, Any],
    risk_score: float,
) -> dict[str, str]:
    """Synthesize deployable Sigma YAML & Suricata IDS rules for an investigated threat."""
    tech_id = mitre.get("technique_id", "T1498")
    tactic = str(mitre.get("tactic", "Impact")).lower().replace(" ", "_")
    safe_label = str(predicted_label).replace('"', "")
    level = "critical" if risk_score >= 85 else "high" if risk_score >= 65 else "medium"

    sigma_yaml = f"""title: NetworkGuard - {safe_label} Detection ({tech_id})
id: ng-{tech_id.lower().replace('.', '-')}-{source_ip.replace('.', '-')}
status: experimental
description: Auto-generated Sigma rule from NetworkGuard Multi-Agent SOC for {safe_label} activity.
tags:
  - attack.{tactic}
  - attack.{tech_id.lower()}
logsource:
  category: network_connection
  product: networkguard
detection:
  selection:
    src_ip: '{source_ip}'
    dst_ip: '{dest_ip}'
    predicted_label: '{safe_label}'
  condition: selection
falsepositives:
  - Authorized vulnerability scanners or load tests
level: {level}
"""

    sid = abs(hash(f"{source_ip}{tech_id}")) % 900000 + 1000000
    suricata_rule = (
        f'alert ip {source_ip} any -> {dest_ip} any '
        f'(msg:"NetworkGuard {safe_label} [{tech_id}]"; '
        f'classtype:attempted-dos; sid:{sid}; rev:1;)'
    )

    return {
        "sigma_yaml": sigma_yaml,
        "suricata_rule": suricata_rule,
    }
