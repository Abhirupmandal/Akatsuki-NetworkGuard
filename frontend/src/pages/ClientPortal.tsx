import React, { useState } from 'react';
import { ShieldCheck, AlertTriangle, ShieldAlert, CheckCircle2, Lock, Unlock, Send } from 'lucide-react';
import { useApi } from '../hooks/useApi';
import { getApiUrl, getAuthHeaders } from '../config';

interface ClientConnection {
  timestamp: string;
  source_ip: string;
  dest_ip: string;
  predicted_label: string;
  risk_score: number;
  safety_pct: number;
  friendly_title: string;
  plain_explanation: string;
  badge: string;
  is_blocked: boolean;
}

interface ClientSummary {
  overall_status: 'SAFE' | 'CAUTION' | 'AT_RISK';
  safety_score: number;
  headline: string;
  advice: string;
  total_checked: number;
  suspicious_count: number;
  protected_count: number;
  connections: ClientConnection[];
}

export const ClientPortal: React.FC = () => {
  const role = localStorage.getItem('auth_role') || 'Client User';
  const canBlockDirectly = role === 'Tier-1 Analyst' || role === 'Tier-3 Operator';
  const { data, loading, mutate } = useApi<ClientSummary>('/api/client/summary', 'client_summary', 3000);
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [busyIp, setBusyIp] = useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);

  const handleReportToTeam = async (conn: ClientConnection) => {
    setBusyIp(conn.source_ip);
    setActionFeedback(null);
    try {
      const res = await fetch(getApiUrl('/api/tickets'), {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          source_ip: conn.source_ip,
          dest_ip: conn.dest_ip,
          predicted_label: conn.predicted_label,
          risk_score: conn.risk_score,
          user_note: `Escalated from My Network Health (${conn.friendly_title}).`,
        }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setActionFeedback(`Ticket #${json.ticket.id} sent to SOC Analysts & Admins! Track it in Team & Profiles.`);
    } catch (e) {
      setActionFeedback(e instanceof Error ? e.message : 'Failed to send report');
    } finally {
      setBusyIp(null);
    }
  };

  const handleToggleProtect = async (conn: ClientConnection) => {
    setBusyIp(conn.source_ip);
    setActionFeedback(null);
    const endpoint = conn.is_blocked ? '/api/mitigate/unblock' : '/api/mitigate/block';
    const body = conn.is_blocked
      ? { source_ip: conn.source_ip }
      : {
          source_ip: conn.source_ip,
          predicted_label: conn.predicted_label,
          risk_score: conn.risk_score,
        };
    try {
      const res = await fetch(getApiUrl(endpoint), {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setActionFeedback(
        conn.is_blocked
          ? `Unblocked ${conn.source_ip} — traffic allowed again.`
          : `Protected! ${conn.source_ip} has been isolated.`
      );
      await mutate();
    } catch (e) {
      setActionFeedback(e instanceof Error ? e.message : 'Action failed');
    } finally {
      setBusyIp(null);
    }
  };

  if (loading && !data) {
    return <div className="p-6 text-textMuted">Checking your network health...</div>;
  }

  const status = data?.overall_status || 'SAFE';
  const bannerStyle =
    status === 'AT_RISK'
      ? 'bg-critical/10 border-critical/30 text-critical'
      : status === 'CAUTION'
      ? 'bg-medium/10 border-medium/30 text-medium'
      : 'bg-benign/10 border-benign/30 text-benign';

  const StatusIcon =
    status === 'AT_RISK' ? ShieldAlert : status === 'CAUTION' ? AlertTriangle : ShieldCheck;

  const visibleConnections = (data?.connections || []).filter(c =>
    onlyFlagged ? c.badge !== 'Safe' : true
  );

  return (
    <div className="flex flex-col h-full p-6 overflow-y-auto space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-textMain tracking-tight">My Network Health</h1>
          <p className="text-textMuted text-sm mt-1">
            Simple, plain-English view of your connection safety — no technical jargon required
          </p>
        </div>
        <span className="text-xs font-mono px-3 py-1.5 rounded-full bg-surface border border-border text-textMuted">
          Auto-checking every 3s
        </span>
      </header>

      {/* Big Traffic-Light Status Banner */}
      <section className={`border rounded-2xl p-6 flex flex-wrap items-center justify-between gap-6 ${bannerStyle}`}>
        <div className="flex items-center gap-4">
          <div className="p-3 rounded-xl bg-background/60 border border-current/20">
            <StatusIcon className="w-8 h-8" />
          </div>
          <div>
            <div className="text-xs font-mono uppercase tracking-wider opacity-80">
              Current Status: {status.replace('_', ' ')}
            </div>
            <h2 className="text-xl font-bold text-textMain mt-0.5">
              {data?.headline || 'Your Network Is Safe'}
            </h2>
            <p className="text-sm text-textMain/80 mt-1">{data?.advice}</p>
          </div>
        </div>
        <div className="text-right bg-background/60 border border-border rounded-xl px-5 py-3">
          <div className="text-[11px] font-mono uppercase text-textMuted">Safety Score</div>
          <div className="text-3xl font-black font-mono text-textMain">
            {data?.safety_score ?? 100}%
          </div>
        </div>
      </section>

      {/* 3 Simple Summary Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-surface border border-border rounded-xl p-4">
          <div className="text-xs text-textMuted uppercase font-mono">Connections Checked</div>
          <div className="text-2xl font-bold font-mono text-textMain mt-1">
            {data?.total_checked ?? 0}
          </div>
          <p className="text-xs text-textMuted mt-1">Recent websites &amp; apps your network talked to</p>
        </div>
        <div className="bg-surface border border-border rounded-xl p-4">
          <div className="text-xs text-textMuted uppercase font-mono">Unusual / Needs Review</div>
          <div className="text-2xl font-bold font-mono text-medium mt-1">
            {data?.suspicious_count ?? 0}
          </div>
          <p className="text-xs text-textMuted mt-1">Connections that look busier or unusual</p>
        </div>
        <div className="bg-surface border border-border rounded-xl p-4">
          <div className="text-xs text-textMuted uppercase font-mono">Protected / Blocked</div>
          <div className="text-2xl font-bold font-mono text-benign mt-1">
            {data?.protected_count ?? 0}
          </div>
          <p className="text-xs text-textMuted mt-1">Suspicious sources currently isolated</p>
        </div>
      </div>

      {actionFeedback && (
        <div className="bg-surface border border-border rounded-lg px-4 py-2.5 text-xs font-mono text-textMain flex items-center justify-between">
          <span>{actionFeedback}</span>
          <button onClick={() => setActionFeedback(null)} className="text-textMuted hover:text-textMain">
            Dismiss
          </button>
        </div>
      )}

      {/* Simple Connection Activity List */}
      <section className="bg-surface border border-border rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-base font-semibold text-textMain">Recent Network Activity</h3>
          <div className="flex gap-2">
            <button
              onClick={() => setOnlyFlagged(false)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium border ${
                !onlyFlagged ? 'bg-surfaceHover text-textMain border-border' : 'text-textMuted border-transparent'
              }`}
            >
              Show All
            </button>
            <button
              onClick={() => setOnlyFlagged(true)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium border ${
                onlyFlagged ? 'bg-medium/15 text-medium border-medium/30' : 'text-textMuted border-transparent'
              }`}
            >
              Only Needs Review
            </button>
          </div>
        </div>

        <div className="space-y-3">
          {visibleConnections.length === 0 ? (
            <div className="text-center py-8 text-textMuted text-sm flex flex-col items-center gap-2">
              <CheckCircle2 className="w-8 h-8 text-benign opacity-70" />
              No unusual connections right now. Everything looks safe!
            </div>
          ) : (
            visibleConnections.map((conn, idx) => (
              <div
                key={`${conn.source_ip}-${conn.dest_ip}-${idx}`}
                className="bg-background/60 border border-border rounded-xl p-4 flex flex-wrap items-center justify-between gap-4"
              >
                <div className="space-y-1 max-w-2xl">
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <span className="font-semibold text-sm text-textMain">{conn.friendly_title}</span>
                    <span
                      className={`text-[11px] font-mono px-2 py-0.5 rounded-full border ${
                        conn.badge === 'Blocked & Safe' || conn.badge === 'Safe'
                          ? 'bg-benign/10 text-benign border-benign/25'
                          : conn.badge === 'High Risk'
                          ? 'bg-critical/10 text-critical border-critical/25'
                          : 'bg-medium/10 text-medium border-medium/25'
                      }`}
                    >
                      {conn.badge}
                    </span>
                  </div>
                  <p className="text-xs text-textMuted">{conn.plain_explanation}</p>
                  <p className="text-[11px] font-mono text-textMuted/80">
                    From {conn.source_ip} → {conn.dest_ip} · Safety: {conn.safety_pct}%
                  </p>
                </div>

                {conn.badge !== 'Safe' && (
                  <div className="flex gap-2">
                    <button
                      disabled={busyIp === conn.source_ip}
                      onClick={() => handleReportToTeam(conn)}
                      className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-semibold border bg-low/10 text-low border-low/30 hover:bg-low/20"
                    >
                      <Send className="w-3.5 h-3.5" />
                      Report to SOC Team
                    </button>
                    {canBlockDirectly && (
                      <button
                        disabled={busyIp === conn.source_ip}
                        onClick={() => handleToggleProtect(conn)}
                        className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold border transition-colors ${
                          conn.is_blocked
                            ? 'bg-benign/10 text-benign border-benign/30 hover:bg-benign/20'
                            : 'bg-critical/10 text-critical border-critical/30 hover:bg-critical/20'
                        }`}
                      >
                        {conn.is_blocked ? <Unlock className="w-3.5 h-3.5" /> : <Lock className="w-3.5 h-3.5" />}
                        {busyIp === conn.source_ip
                          ? 'Updating...'
                          : conn.is_blocked
                          ? 'Unblock'
                          : 'Protect / Block'}
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </section>
    </div>
  );
};
