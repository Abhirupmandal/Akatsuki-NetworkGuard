import React, { useState, useEffect } from 'react';
import { Users, Shield, CheckCircle2, XCircle, Cpu, Lock, UserCog, KeyRound, Save } from 'lucide-react';
import { useApi } from '../hooks/useApi';
import { getApiUrl, getAuthHeaders } from '../config';

interface Ticket {
  id: number;
  timestamp: string;
  reported_by: string;
  reporter_role: string;
  source_ip: string;
  dest_ip: string;
  predicted_label: string;
  risk_score: number;
  user_note: string;
  status: string;
  assigned_analyst?: string;
  analyst_note?: string;
  investigation_id?: string;
  resolved_by?: string;
  resolution_note?: string;
}

export const TeamCollab: React.FC = () => {
  const role = localStorage.getItem('auth_role') || 'Client User';
  const username = localStorage.getItem('auth_user') || 'operator';
  const isAdmin = role === 'Tier-3 Operator';
  const isAnalystOrAdmin = role === 'Tier-1 Analyst' || isAdmin;

  const { data: profile, mutate: refreshProfile } = useApi<{
    username: string;
    role: string;
    display_name?: string;
    department?: string;
    permissions: string[];
  }>('/api/auth/me', 'auth_me');
  const { data: ticketsData, mutate: refreshTickets } = useApi<{ tickets: Ticket[] }>('/api/tickets', 'tickets', 3000);
  const { data: usersData, mutate: refreshUsers } = useApi<{ users: any[] }>(
    isAdmin ? '/api/users' : '/api/auth/me',
    'users',
    5000
  );

  const [busyTicket, setBusyTicket] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState('');
  const [department, setDepartment] = useState('Security Operations');
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');

  useEffect(() => {
    if (profile) {
      setDisplayName(profile.display_name || profile.username);
      setDepartment(profile.department || 'Security Operations');
    }
  }, [profile]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    try {
      const res = await fetch(getApiUrl('/api/auth/profile'), {
        method: 'PUT',
        headers: getAuthHeaders(),
        body: JSON.stringify({ display_name: displayName, department }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setFeedback('Profile details updated.');
      await refreshProfile();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : 'Profile update failed');
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setFeedback(null);
    try {
      const res = await fetch(getApiUrl('/api/auth/password'), {
        method: 'PUT',
        headers: getAuthHeaders(),
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setCurrentPassword('');
      setNewPassword('');
      setFeedback('Security key rotated successfully.');
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : 'Password change failed');
    }
  };

  const handleInvestigate = async (ticketId: number) => {
    setBusyTicket(ticketId);
    setFeedback(null);
    try {
      const res = await fetch(getApiUrl(`/api/tickets/${ticketId}/investigate`), {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          analyst_note: `Investigated by ${username} via 8-Agent DAG.`,
          escalate_to_admin: true,
        }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setFeedback(
        `Ticket #${ticketId} investigated (${json.investigation.consensus.decision}) and escalated to Admin.`
      );
      await refreshTickets();
    } catch (e) {
      setFeedback(e instanceof Error ? e.message : 'Investigation failed');
    } finally {
      setBusyTicket(null);
    }
  };

  const handleResolve = async (ticketId: number, action: 'ISOLATE' | 'DISMISS') => {
    setBusyTicket(ticketId);
    setFeedback(null);
    try {
      const res = await fetch(getApiUrl(`/api/tickets/${ticketId}/resolve`), {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          action,
          resolution_note:
            action === 'ISOLATE'
              ? `Approved & isolated by ${username} (${role}).`
              : `Marked safe / false positive by ${username} (${role}).`,
        }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setFeedback(`Ticket #${ticketId} updated to ${json.ticket.status}.`);
      await refreshTickets();
    } catch (e) {
      setFeedback(e instanceof Error ? e.message : 'Resolution failed');
    } finally {
      setBusyTicket(null);
    }
  };

  const handleRoleChange = async (targetUser: string, newRole: string) => {
    setFeedback(null);
    try {
      const res = await fetch(getApiUrl(`/api/users/${encodeURIComponent(targetUser)}/role`), {
        method: 'PUT',
        headers: getAuthHeaders(),
        body: JSON.stringify({ role: newRole }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || `HTTP ${res.status}`);
      setFeedback(`Updated ${targetUser} role to ${newRole}.`);
      await refreshUsers();
    } catch (e) {
      setFeedback(e instanceof Error ? e.message : 'Role update failed');
    }
  };

  const tickets = ticketsData?.tickets || [];
  const users = isAdmin ? usersData?.users || [] : [];

  return (
    <div className="flex flex-col h-full p-6 overflow-y-auto space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Users className="w-6 h-6 text-low" />
            <h1 className="text-2xl font-bold text-textMain tracking-tight">
              {isAnalystOrAdmin ? 'Team Collaboration & Role Profiles' : 'My Profile & Security Requests'}
            </h1>
          </div>
          <p className="text-textMuted text-sm mt-1">
            {isAnalystOrAdmin
              ? 'Client User → Tier-1 Analyst → Tier-3 Admin collaborative security workflow'
              : 'Manage your profile and track the status of your reported security requests'}
          </p>
        </div>
      </header>

      {/* Current User Profile, Edit & Password Rotation */}
      <section className="bg-surface border border-border rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="text-xs font-mono uppercase text-textMuted">Signed-In Profile</div>
            <div className="flex items-center gap-3">
              <span className="text-xl font-bold text-textMain capitalize">
                {profile?.display_name || profile?.username || username}
              </span>
              <span className="text-xs font-mono text-textMuted">@{profile?.username || username}</span>
              <span className="text-xs font-mono px-2.5 py-0.5 rounded-full bg-low/15 text-low border border-low/30">
                {profile?.role || role}
              </span>
            </div>
            <div className="text-xs text-textMuted font-mono">
              Department: {profile?.department || 'Security Operations'}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {(profile?.permissions || []).map((perm, idx) => (
              <span
                key={idx}
                className="text-xs font-mono px-2.5 py-1 rounded bg-background/60 border border-border text-textMain"
              >
                ✓ {perm}
              </span>
            ))}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 pt-3 border-t border-border/50">
          <form onSubmit={handleSaveProfile} className="flex flex-wrap items-end gap-2">
            <div className="flex-1 min-w-[140px]">
              <label className="text-[10px] font-mono uppercase text-textMuted block mb-1">Display Name</label>
              <input
                type="text"
                value={displayName}
                onChange={e => setDisplayName(e.target.value)}
                className="w-full bg-background border border-border rounded px-2.5 py-1.5 text-xs text-textMain font-mono"
              />
            </div>
            <div className="flex-1 min-w-[140px]">
              <label className="text-[10px] font-mono uppercase text-textMuted block mb-1">Department</label>
              <input
                type="text"
                value={department}
                onChange={e => setDepartment(e.target.value)}
                className="w-full bg-background border border-border rounded px-2.5 py-1.5 text-xs text-textMain font-mono"
              />
            </div>
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold bg-low/15 text-low border border-low/30 hover:bg-low/25"
            >
              <Save className="w-3.5 h-3.5" /> Save Profile
            </button>
          </form>

          <form onSubmit={handleChangePassword} className="flex flex-wrap items-end gap-2">
            <div className="flex-1 min-w-[130px]">
              <label className="text-[10px] font-mono uppercase text-textMuted block mb-1">Current Key</label>
              <input
                type="password"
                value={currentPassword}
                onChange={e => setCurrentPassword(e.target.value)}
                placeholder="••••••"
                className="w-full bg-background border border-border rounded px-2.5 py-1.5 text-xs text-textMain font-mono"
              />
            </div>
            <div className="flex-1 min-w-[130px]">
              <label className="text-[10px] font-mono uppercase text-textMuted block mb-1">New Key (6+ chars)</label>
              <input
                type="password"
                value={newPassword}
                onChange={e => setNewPassword(e.target.value)}
                placeholder="••••••"
                className="w-full bg-background border border-border rounded px-2.5 py-1.5 text-xs text-textMain font-mono"
              />
            </div>
            <button
              type="submit"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded text-xs font-semibold bg-surfaceHover text-textMain border border-border hover:bg-border"
            >
              <KeyRound className="w-3.5 h-3.5" /> Rotate Key
            </button>
          </form>
        </div>
      </section>

      {feedback && (
        <div className="bg-surface border border-border rounded-lg px-4 py-2.5 text-xs font-mono text-textMain flex items-center justify-between">
          <span>{feedback}</span>
          <button onClick={() => setFeedback(null)} className="text-textMuted hover:text-textMain">
            Dismiss
          </button>
        </div>
      )}

      {/* Incident Queue (Abstracted for Client User) */}
      <section className="bg-surface border border-border rounded-xl p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2">
            <Shield className="w-4 h-4 text-critical" />{' '}
            {isAnalystOrAdmin ? `Shared Incident Escalation Queue (${tickets.length})` : `My Security Requests (${tickets.length})`}
          </h2>
          {isAnalystOrAdmin && (
            <span className="text-xs font-mono text-textMuted">
              1. Client Reports → 2. Analyst Runs 8-Agent DAG → 3. Admin Approves Isolation
            </span>
          )}
        </div>

        {tickets.length === 0 ? (
          <div className="text-center py-8 text-textMuted text-sm">
            {isAnalystOrAdmin ? (
              <>No incident tickets yet. Clients can escalate suspicious connections from <strong>My Network Health</strong>.</>
            ) : (
              <>You have not reported any security requests yet. Use <strong>My Network Health</strong> to report suspicious activity.</>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {tickets.map(t => (
              <div
                key={t.id}
                className="bg-background/60 border border-border rounded-xl p-4 flex flex-wrap items-center justify-between gap-4"
              >
                <div className="space-y-1 max-w-2xl">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-xs font-bold text-low">#{t.id}</span>
                    <span className="font-semibold text-sm text-textMain">
                      {t.predicted_label} ({t.source_ip} → {t.dest_ip})
                    </span>
                    <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-surface border border-border text-medium">
                      {t.status}
                    </span>
                  </div>
                  {isAnalystOrAdmin ? (
                    <p className="text-xs text-textMuted">
                      Reported by <span className="text-textMain font-mono">{t.reported_by}</span> ({t.reporter_role}) — "{t.user_note}"
                    </p>
                  ) : (
                    <p className="text-xs text-textMuted">"{t.user_note}"</p>
                  )}
                  {t.analyst_note && (
                    <p className="text-xs text-low font-mono">
                      {isAnalystOrAdmin ? `Analyst (${t.assigned_analyst}): ${t.analyst_note} [${t.investigation_id}]` : `Security Team: ${t.analyst_note}`}
                    </p>
                  )}
                  {t.resolution_note && (
                    <p className="text-xs text-benign font-mono">
                      {isAnalystOrAdmin ? `Resolution (${t.resolved_by}): ${t.resolution_note}` : `Status Update: ${t.resolution_note}`}
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap gap-2">
                  {isAnalystOrAdmin && t.status === 'OPEN_FROM_CLIENT' && (
                    <button
                      disabled={busyTicket === t.id}
                      onClick={() => handleInvestigate(t.id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-low/15 text-low border border-low/30 hover:bg-low/25"
                    >
                      <Cpu className="w-3.5 h-3.5" />
                      {busyTicket === t.id ? 'Running...' : 'Investigate (8-Agent DAG)'}
                    </button>
                  )}
                  {isAdmin && t.status !== 'ISOLATED' && t.status !== 'DISMISSED' && (
                    <button
                      disabled={busyTicket === t.id}
                      onClick={() => handleResolve(t.id, 'ISOLATE')}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-critical/15 text-critical border border-critical/30 hover:bg-critical/25"
                    >
                      <Lock className="w-3.5 h-3.5" />
                      Approve Isolation
                    </button>
                  )}
                  {isAnalystOrAdmin && t.status !== 'ISOLATED' && t.status !== 'DISMISSED' && (
                    <button
                      disabled={busyTicket === t.id}
                      onClick={() => handleResolve(t.id, 'DISMISS')}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-benign/10 text-benign border border-benign/30 hover:bg-benign/20"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Mark Safe
                    </button>
                  )}
                  {!isAnalystOrAdmin && (
                    <span className="inline-flex items-center gap-1 text-xs font-mono text-textMuted">
                      {t.status === 'ISOLATED' ? (
                        <CheckCircle2 className="w-4 h-4 text-benign" />
                      ) : (
                        <XCircle className="w-4 h-4 text-medium opacity-70" />
                      )}
                      {t.status === 'OPEN_FROM_CLIENT' ? 'Awaiting Analyst' : t.status}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Admin-Only User & Role Management */}
      {isAdmin && (
        <section className="bg-surface border border-border rounded-xl p-5 space-y-4">
          <h2 className="text-base font-semibold text-textMain flex items-center gap-2">
            <UserCog className="w-4 h-4 text-medium" /> Admin User &amp; Role Management
          </h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-textMuted uppercase font-mono border-b border-border">
                <tr>
                  <th className="py-2 px-3">Username</th>
                  <th className="py-2 px-3">Current Role</th>
                  <th className="py-2 px-3">Change Role</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/50">
                {users.map((u: any) => (
                  <tr key={u.username}>
                    <td className="py-2.5 px-3 font-mono text-textMain font-semibold">{u.username}</td>
                    <td className="py-2.5 px-3 font-mono text-low">{u.role}</td>
                    <td className="py-2.5 px-3">
                      <select
                        value={u.role}
                        onChange={e => handleRoleChange(u.username, e.target.value)}
                        className="bg-background border border-border rounded px-2 py-1 text-xs font-mono text-textMain"
                      >
                        <option value="Client User">Client User</option>
                        <option value="Tier-1 Analyst">Tier-1 Analyst</option>
                        <option value="Tier-3 Operator">Tier-3 Operator</option>
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
};
