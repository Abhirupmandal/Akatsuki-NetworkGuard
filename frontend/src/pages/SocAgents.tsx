import React, { useState, useEffect } from 'react';
import { Bot, ShieldCheck, Lock, Cpu, Play, CheckCircle2, AlertTriangle, Link2, Network, FileCode2, Radio, Copy } from 'lucide-react';
import { useApi } from '../hooks/useApi';
import { getApiUrl, getAuthHeaders, API_BASE_URL } from '../config';

interface FlowRecord {
  source_ip: string;
  dest_ip: string;
  predicted_label: string;
  severity: number;
  is_anomaly: number;
  risk_score: number;
}

interface AgentStep {
  agent: string;
  stage?: number;
  role: string;
  status: string;
  vote?: string;
  confidence?: number;
  summary: string;
}

interface Investigation {
  investigation_id: string;
  timestamp: string;
  source_ip: string;
  dest_ip: string;
  predicted_label: string;
  risk_score: number;
  duration_ms: number;
  recommended_action: string;
  playbook: string[];
  message_bus?: Array<{ from: string; to: string; type: string; detail: string }>;
  consensus?: {
    quorum_score: number;
    decision: string;
    dissenters: string[];
    votes: Array<{ agent: string; vote: string; weight: number; confidence: number }>;
  };
  adversarial?: {
    robustness_score: number;
    perturbed_risk_score: number;
    evasion_resistant: boolean;
  };
  rules?: {
    sigma_yaml: string;
    suricata_rule: string;
  };
  mitre: {
    tactic_id: string;
    tactic: string;
    technique_id: string;
    technique: string;
    kill_chain: string;
    d3fend: string[];
    sla: string;
  };
  agents: AgentStep[];
}

export const SocAgents: React.FC = () => {
  const { data: flows } = useApi<FlowRecord[]>('/api/flows', 'flow_risk_scores', 5000);
  const { data: mitreData } = useApi<{ matrix: any[]; total_mapped_detections: number }>('/api/mitre/matrix', 'mitre_matrix', 5000);
  const { data: posture } = useApi<{ pillars: any[]; audit_integrity: { valid: boolean; entries: number } }>('/api/devsecops/posture', 'devsecops_posture', 5000);
  const { data: auditData, mutate: refreshAudit } = useApi<{ logs: any[] }>('/api/audit/logs?limit=8', 'audit_logs', 5000);
  const { data: graphData, mutate: refreshGraph } = useApi<{ nodes: any[]; edges: any[]; summary: any }>('/api/graph/topology', 'graph_topology', 5000);

  const threatFlows = (flows || []).filter(f => f.predicted_label !== 'BENIGN');
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [running, setRunning] = useState(false);
  const [activeInv, setActiveInv] = useState<Investigation | null>(null);
  const [blastSim, setBlastSim] = useState<any | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [copiedRule, setCopiedRule] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [containmentMsg, setContainmentMsg] = useState<string | null>(null);

  useEffect(() => {
    const wsUrl = API_BASE_URL.replace(/^http/, 'ws').replace(/\/$/, '') + '/ws/soc-stream';
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => setWsConnected(false);
      ws.onerror = () => setWsConnected(false);
    } catch {
      setWsConnected(false);
    }
    return () => {
      if (ws && ws.readyState === WebSocket.OPEN) ws.close();
    };
  }, []);

  const targetFlow = threatFlows[selectedIdx] || threatFlows[0];

  const handleRunOrchestration = async () => {
    if (!targetFlow) return;
    setRunning(true);
    setErrorMsg(null);
    setContainmentMsg(null);
    setBlastSim(null);
    try {
      const [invRes, blastRes] = await Promise.all([
        fetch(getApiUrl('/api/agents/investigate'), {
          method: 'POST',
          headers: getAuthHeaders(),
          body: JSON.stringify(targetFlow),
        }),
        fetch(getApiUrl('/api/graph/blast-radius'), {
          method: 'POST',
          headers: getAuthHeaders(),
          body: JSON.stringify({ source_ip: targetFlow.source_ip }),
        }),
      ]);
      const invJson = await invRes.json();
      if (!invRes.ok) throw new Error(invJson.detail || `HTTP ${invRes.status}`);
      setActiveInv(invJson.investigation);
      if (blastRes.ok) setBlastSim(await blastRes.json());
      await Promise.all([refreshAudit(), refreshGraph()]);
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : 'Agent orchestration failed');
    } finally {
      setRunning(false);
    }
  };

  const handleExecuteContainment = async () => {
    if (!activeInv) return;
    setErrorMsg(null);
    try {
      const res = await fetch(getApiUrl('/api/mitigate/block'), {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          source_ip: activeInv.source_ip,
          predicted_label: activeInv.predicted_label,
          risk_score: activeInv.risk_score,
        }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setContainmentMsg(json.message);
      await Promise.all([refreshAudit(), refreshGraph()]);
    } catch (e) {
      setErrorMsg(e instanceof Error ? e.message : 'Containment execution failed');
    }
  };

  const copyText = (label: string, text: string) => {
    navigator.clipboard?.writeText(text);
    setCopiedRule(label);
    setTimeout(() => setCopiedRule(null), 1500);
  };

  return (
    <div className="flex flex-col h-full p-6 overflow-y-auto space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Bot className="w-6 h-6 text-low" />
            <h1 className="text-2xl font-bold text-textMain tracking-tight">
              Autonomous SOC, Attack Graph &amp; DevSecOps
            </h1>
          </div>
          <p className="text-textMuted text-sm mt-1">
            8-Agent Hierarchical DAG &amp; Consensus Orchestration · Adversarial ML Probe · Blast Radius · Sigma/Suricata · 10-Pillar DevSecOps
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`inline-flex items-center gap-1.5 text-xs font-mono px-2.5 py-1.5 rounded border ${
            wsConnected ? 'bg-benign/10 text-benign border-benign/30' : 'bg-surface text-textMuted border-border'
          }`}>
            <Radio className="w-3.5 h-3.5" />
            WS: {wsConnected ? 'STREAMING' : 'STANDBY'}
          </span>
          {posture?.audit_integrity && (
            <span className={`inline-flex items-center gap-1.5 text-xs font-mono px-3 py-1.5 rounded border ${
              posture.audit_integrity.valid
                ? 'bg-benign/10 text-benign border-benign/30'
                : 'bg-critical/10 text-critical border-critical/30'
            }`}>
              <Link2 className="w-3.5 h-3.5" />
              AUDIT CHAIN: {posture.audit_integrity.valid ? 'VERIFIED' : 'BROKEN'} ({posture.audit_integrity.entries})
            </span>
          )}
        </div>
      </header>

      {/* 8-Agent Orchestrator */}
      <section className="bg-surface border border-border rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-textMain flex items-center gap-2">
              <Cpu className="w-4 h-4 text-low" /> 8-Agent Hierarchical DAG &amp; Consensus Pipeline
            </h2>
            <p className="text-xs text-textMuted mt-0.5">
              Stage 1 Parallel [Triage, MITRE, ThreatHunt, Adversarial] → Stage 2 [Forensic, Compliance] → Stage 3 [ConsensusJudge] → Stage 4 [Responder]
            </p>
          </div>
          <div className="flex items-center gap-3">
            <select
              value={selectedIdx}
              onChange={e => setSelectedIdx(Number(e.target.value))}
              className="bg-background border border-border rounded-lg px-3 py-1.5 text-xs font-mono text-textMain"
            >
              {threatFlows.map((f, idx) => (
                <option key={`${f.source_ip}-${idx}`} value={idx}>
                  {f.predicted_label} · {f.source_ip} (Risk {f.risk_score.toFixed(0)})
                </option>
              ))}
            </select>
            <button
              onClick={handleRunOrchestration}
              disabled={running || !targetFlow}
              className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg text-xs font-semibold bg-low/15 text-low border border-low/30 hover:bg-low/25 disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5" />
              {running ? 'Orchestrating...' : 'Run 8-Agent DAG'}
            </button>
          </div>
        </div>

        {errorMsg && (
          <div className="bg-critical/10 border border-critical/30 rounded-lg px-4 py-2 text-xs font-mono text-critical">
            {errorMsg}
          </div>
        )}
        {containmentMsg && (
          <div className="bg-benign/10 border border-benign/30 rounded-lg px-4 py-2 text-xs font-mono text-benign">
            {containmentMsg}
          </div>
        )}

        {activeInv && (
          <div className="space-y-4 pt-2">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
              {activeInv.agents.map((step, idx) => (
                <div key={step.agent} className="bg-background/60 border border-border rounded-lg p-3.5 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-mono font-bold text-low">
                      S{step.stage ?? idx + 1} · {step.agent}
                    </span>
                    <CheckCircle2 className="w-3.5 h-3.5 text-benign" />
                  </div>
                  <p className="text-[11px] text-textMuted">{step.role}</p>
                  {step.vote && (
                    <div className="text-[10px] font-mono text-medium">
                      Vote: {step.vote} ({Math.round((step.confidence ?? 0.9) * 100)}%)
                    </div>
                  )}
                  <p className="text-xs text-textMain leading-relaxed pt-1">{step.summary}</p>
                </div>
              ))}
            </div>

            {activeInv.consensus && activeInv.message_bus && (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="bg-background/60 border border-border rounded-lg p-4 space-y-2">
                  <div className="flex items-center justify-between text-xs font-mono">
                    <span className="uppercase text-textMuted">Consensus Quorum Matrix</span>
                    <span className="text-benign font-bold">
                      {activeInv.consensus.quorum_score}% → {activeInv.consensus.decision}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {activeInv.consensus.votes.map(v => (
                      <span key={v.agent} className="text-[11px] font-mono px-2 py-1 rounded bg-surface border border-border text-textMain">
                        {v.agent}: <strong className={v.vote === 'CONTAIN' ? 'text-critical' : 'text-medium'}>{v.vote}</strong> (w={v.weight})
                      </span>
                    ))}
                  </div>
                </div>
                <div className="bg-background/60 border border-border rounded-lg p-4 space-y-2">
                  <div className="text-xs font-mono uppercase text-textMuted">Inter-Agent Message Bus</div>
                  <div className="space-y-1 text-[11px] font-mono">
                    {activeInv.message_bus.map((m, i) => (
                      <div key={i} className="text-textMain">
                        <span className="text-low">[{m.type}]</span> {m.from} → {m.to}: <span className="text-textMuted">{m.detail}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <div className="bg-background/60 border border-border rounded-lg p-4 flex flex-col justify-between gap-3">
                <div className="space-y-1.5">
                  <div className="text-xs font-mono uppercase text-textMuted">
                    SOAR Playbook ({activeInv.recommended_action} · {activeInv.duration_ms} ms)
                  </div>
                  <ul className="space-y-1 text-xs font-mono text-textMain">
                    {activeInv.playbook.map((line, i) => (
                      <li key={i}>{line}</li>
                    ))}
                  </ul>
                </div>
                <div className="flex items-center justify-between pt-2 border-t border-border/50">
                  {blastSim && (
                    <span className="text-xs font-mono text-medium">
                      What-If Quarantine: severs {blastSim.severed_reachable_targets} path(s), blast radius {blastSim.before_blast_radius_pct}% → 0%
                    </span>
                  )}
                  <button
                    onClick={handleExecuteContainment}
                    className="px-4 py-2 rounded-lg text-xs font-semibold bg-critical/15 text-critical border border-critical/30 hover:bg-critical/25 ml-auto"
                  >
                    Execute Zero-Trust Isolation
                  </button>
                </div>
              </div>

              {activeInv.rules && (
                <div className="bg-background/60 border border-border rounded-lg p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-mono uppercase text-textMuted flex items-center gap-1.5">
                      <FileCode2 className="w-3.5 h-3.5 text-low" /> Auto-Generated Detection-as-Code
                    </span>
                    <div className="flex gap-2">
                      <button
                        onClick={() => copyText('Sigma', activeInv.rules!.sigma_yaml)}
                        className="inline-flex items-center gap-1 text-[11px] font-mono px-2 py-0.5 rounded bg-surface border border-border text-textMain hover:bg-surfaceHover"
                      >
                        <Copy className="w-3 h-3" /> {copiedRule === 'Sigma' ? 'Copied!' : 'Sigma'}
                      </button>
                      <button
                        onClick={() => copyText('Suricata', activeInv.rules!.suricata_rule)}
                        className="inline-flex items-center gap-1 text-[11px] font-mono px-2 py-0.5 rounded bg-surface border border-border text-textMain hover:bg-surfaceHover"
                      >
                        <Copy className="w-3 h-3" /> {copiedRule === 'Suricata' ? 'Copied!' : 'Suricata'}
                      </button>
                    </div>
                  </div>
                  <pre className="text-[11px] font-mono text-benign bg-surface p-2.5 rounded border border-border overflow-x-auto max-h-36">
                    {activeInv.rules.suricata_rule}
                    {'\n\n'}
                    {activeInv.rules.sigma_yaml}
                  </pre>
                </div>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Attack Graph & Blast Radius */}
      <section className="bg-surface border border-border rounded-xl p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2">
            <Network className="w-4 h-4 text-medium" /> Lateral Movement Attack Graph &amp; Blast Radius
          </h2>
          {graphData?.summary && (
            <span className="text-xs font-mono text-textMuted">
              {graphData.summary.total_nodes} hosts · {graphData.summary.total_edges} flows · {graphData.summary.active_pivot_risks} active pivot risks · {graphData.summary.isolated_nodes} isolated
            </span>
          )}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
          {(graphData?.nodes || []).slice(0, 8).map((node: any) => (
            <div
              key={node.id}
              className={`p-3 rounded-lg border text-xs font-mono space-y-1 ${
                node.isolated
                  ? 'bg-benign/5 border-benign/30'
                  : node.max_risk >= 65
                  ? 'bg-critical/5 border-critical/30'
                  : 'bg-background/60 border-border'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-bold text-textMain">{node.id}</span>
                <span className={node.isolated ? 'text-benign' : node.max_risk >= 65 ? 'text-critical' : 'text-textMuted'}>
                  {node.isolated ? 'ISOLATED' : `Risk ${node.max_risk}`}
                </span>
              </div>
              <div className="text-[11px] text-textMuted">
                Blast Radius: <span className="text-textMain">{node.blast_radius_pct}%</span> ({node.reachable_targets.length} reachable)
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* MITRE ATT&CK Matrix */}
      <section className="bg-surface border border-border rounded-xl p-5">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-critical" /> MITRE ATT&amp;CK v15 &amp; D3FEND Coverage
          </h2>
          <span className="text-xs font-mono text-textMuted">
            {mitreData?.total_mapped_detections ?? 0} mapped detections
          </span>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {(mitreData?.matrix || []).map((item: any) => (
            <div key={item.technique_id} className="bg-background/60 border border-border rounded-lg p-3.5 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-mono font-bold text-critical">
                  {item.tactic_id} · {item.tactic}
                </span>
                <span className="text-[11px] font-mono bg-surfaceHover px-2 py-0.5 rounded text-textMain">
                  {item.detections} hits
                </span>
              </div>
              <div className="text-xs font-semibold text-textMain">
                {item.technique_id}: {item.technique}
              </div>
              <div className="text-[11px] text-textMuted">
                Class: <span className="text-textMain font-mono">{item.attack_class}</span> · Kill Chain: {item.kill_chain}
              </div>
              <div className="text-[11px] font-mono text-benign pt-1">
                D3FEND: {(item.d3fend || []).join(' | ')}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* 10 DevSecOps Pillars + Audit Trail */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <section className="bg-surface border border-border rounded-xl p-5">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2 mb-4">
            <ShieldCheck className="w-4 h-4 text-benign" /> 10 Advanced DevSecOps Controls
          </h2>
          <div className="space-y-2">
            {(posture?.pillars || []).map((p: any) => (
              <div key={p.id} className="flex items-center justify-between p-2.5 bg-background/50 border border-border rounded-lg text-xs">
                <div>
                  <span className="font-mono font-bold text-low mr-2">{p.id}</span>
                  <span className="font-semibold text-textMain">{p.name}</span>
                  <span className="text-textMuted ml-2">({p.tool})</span>
                </div>
                <span className="font-mono text-[10px] uppercase px-2 py-0.5 rounded bg-benign/10 text-benign border border-benign/20">
                  {p.status}
                </span>
              </div>
            ))}
          </div>
        </section>

        <section className="bg-surface border border-border rounded-xl p-5">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2 mb-4">
            <Lock className="w-4 h-4 text-medium" /> Immutable SHA-256 Audit Ledger
          </h2>
          <div className="space-y-2">
            {(auditData?.logs || []).length === 0 ? (
              <p className="text-xs text-textMuted">No audit events recorded yet. Run an investigation or SOAR action.</p>
            ) : (
              (auditData?.logs || []).map((log: any) => (
                <div key={log.id} className="p-2.5 bg-background/50 border border-border rounded-lg text-xs font-mono space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="text-textMain font-semibold">
                      #{log.id} {log.action} → {log.target}
                    </span>
                    <span className="text-textMuted text-[10px]">by {log.actor}</span>
                  </div>
                  <div className="text-[10px] text-textMuted truncate">
                    hash: {log.entry_hash}
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
};
