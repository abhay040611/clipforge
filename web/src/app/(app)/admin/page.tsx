"use client";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Card, Empty, Notice, Spinner, Stat } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AdminTabs } from "./admin-tabs";

type Check = { ok: boolean; ms?: number; error?: string; [k: string]: unknown };
type Health = {
  database: Check; redis: Check; storage: Check; workers: Check; disk: Check; ffmpeg: { ok: boolean };
  ai_provider: { configured: boolean; provider: string; model: string | null }; payments: Record<string, boolean>; env: string;
};
type Point = { day: string; value: number };
type Analytics = {
  days: number; new_users: Point[]; minutes_uploaded: Point[]; exports: Point[]; jobs_by_status: Record<string, number>;
  ai_cost_usd: number; credits_charged: number; totals: { users: number; jobs: number };
};
type Flag = { key: string; description: string; enabled: boolean; updated_at: string | null };
type Errors = {
  failed_jobs: { id: string; kind: string; email: string; error_code: string | null; error: string | null; finished_at: string | null }[];
  events: { action: string; target: string | null; at: string }[]; unprocessed_webhooks: number;
};

const sum = (p: Point[]) => p.reduce((a, b) => a + b.value, 0);

function detail(name: string, c: Check): string {
  if (!c.ok) return c.error ? `error: ${c.error}` : "down";
  if (name === "database") return `schema ${c.schema_revision}`;
  if (name === "redis") return `queues ${Object.entries((c.queues as Record<string, number>) || {}).map(([q, n]) => `${q}:${n}`).join(" ")}`;
  if (name === "workers") return ((c.workers as string[]) || []).length ? `${(c.workers as string[]).length} online` : `none online (${c.mode ?? "celery"})`;
  if (name === "disk") return `${c.free_gb} GB free, ${c.used_pct}% used`;
  return c.ms !== undefined ? `${c.ms} ms` : "ok";
}

export default function AdminOverview() {
  const { user } = useSession();
  const [h, setH] = useState<Health | null>(null);
  const [a, setA] = useState<Analytics | null>(null);
  const [flags, setFlags] = useState<Flag[]>([]);
  const [errs, setErrs] = useState<Errors | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const isAdmin = user.role === "admin";

  const load = useCallback(() => {
    Promise.all([api<Health>("/admin/health"), api<Analytics>("/admin/analytics?days=30"), api<Flag[]>("/admin/flags"), api<Errors>("/admin/errors")])
      .then(([x, y, z, w]) => { setH(x); setA(y); setFlags(z); setErrs(w); }).catch(() => {});
  }, []);
  useEffect(load, [load]);

  if (user.role !== "admin" && user.role !== "support") return <Empty title="Admins only" />;
  if (!h || !a || !errs) return <Spinner />;

  const toggle = async (f: Flag) => {
    try { await api(`/admin/flags/${f.key}`, { method: "PUT", json: { enabled: !f.enabled } }); load(); }
    catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't change the flag." }); }
  };
  const reap = async () => {
    try {
      const r = await api<{ reaped: number }>("/admin/jobs/reap", { method: "POST" });
      setMsg({ tone: "ok", text: r.reaped ? `Stopped ${r.reaped} stuck job(s) and returned their credits.` : "No stuck jobs." });
      load();
    } catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Failed." }); }
  };

  const checks: [string, Check][] = [["database", h.database], ["redis", h.redis], ["storage", h.storage], ["workers", h.workers], ["disk", h.disk]];
  const failed = Object.entries(a.jobs_by_status).filter(([k]) => k.endsWith(":failed")).reduce((s, [, n]) => s + n, 0);
  const allJobs = Object.values(a.jobs_by_status).reduce((s, n) => s + n, 0);

  return (
    <>
      <PageHeader title="Admin" sub={`System health, usage and switches · ${h.env}`} />
      <AdminTabs />
      {msg && <div className="mb-6"><Notice tone={msg.tone}>{msg.text}</Notice></div>}

      <h2 className="mb-3 font-medium">Health</h2>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {checks.map(([name, c]) => (
          <Card key={name} className="flex items-center justify-between gap-3 py-3">
            <div><div className="text-sm font-medium capitalize">{name}</div><div className="text-xs text-muted">{detail(name, c)}</div></div>
            <Badge tone={c.ok ? "ok" : "danger"}>{c.ok ? "ok" : "down"}</Badge>
          </Card>
        ))}
        <Card className="flex items-center justify-between gap-3 py-3">
          <div><div className="text-sm font-medium">ffmpeg · AI · payments</div>
            <div className="text-xs text-muted">
              AI {h.ai_provider.configured ? `${h.ai_provider.provider} (${h.ai_provider.model})` : "off (heuristic only)"} ·{" "}
              {Object.entries(h.payments).map(([k, v]) => `${k} ${v ? "on" : "off"}`).join(", ")}
            </div></div>
          <Badge tone={h.ffmpeg.ok ? "ok" : "danger"}>{h.ffmpeg.ok ? "ok" : "no ffmpeg"}</Badge>
        </Card>
      </div>

      <h2 className="mb-3 mt-10 font-medium">Last 30 days</h2>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="New users" value={sum(a.new_users)} sub={`${a.totals.users} active in total`} />
        <Stat label="Minutes uploaded" value={Math.round(sum(a.minutes_uploaded))} sub={`${sum(a.exports)} exports`} />
        <Stat label="Jobs" value={allJobs} sub={`${failed} failed`} />
        <Stat label="AI cost" value={`$${a.ai_cost_usd.toFixed(2)}`} sub={`${a.credits_charged} credits charged`} />
      </div>

      <h2 className="mb-3 mt-10 font-medium">Feature switches</h2>
      <div className="grid gap-3">
        {flags.map((f) => (
          <Card key={f.key} className="flex items-center justify-between gap-4 py-3">
            <div><div className="text-sm font-medium">{f.description}</div><div className="text-xs text-faint">{f.key}</div></div>
            <div className="flex items-center gap-3">
              <Badge tone={f.enabled ? "ok" : "warn"}>{f.enabled ? "on" : "off"}</Badge>
              {isAdmin && <Button variant="ghost" onClick={() => toggle(f)}>{f.enabled ? "Turn off" : "Turn on"}</Button>}
            </div>
          </Card>
        ))}
      </div>

      <div className="mb-3 mt-10 flex items-center justify-between">
        <h2 className="font-medium">Problems</h2>
        {isAdmin && <Button variant="ghost" onClick={reap}>Stop stuck jobs</Button>}
      </div>
      <p className="mb-3 text-sm text-muted">{errs.unprocessed_webhooks} unprocessed payment webhooks (should stay at 0).</p>
      {errs.failed_jobs.length === 0 && errs.events.length === 0 ? <Empty title="Nothing has failed" /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface text-left text-xs text-faint"><tr><th className="p-3">When</th><th className="p-3">What</th><th className="p-3">Detail</th></tr></thead>
            <tbody className="divide-y divide-border">
              {errs.failed_jobs.map((j) => (
                <tr key={j.id} className="bg-bg">
                  <td className="p-3 text-muted">{j.finished_at ? new Date(j.finished_at).toLocaleString() : "–"}</td>
                  <td className="p-3">{j.kind} job · {j.email}</td>
                  <td className="p-3 text-muted">{j.error_code}: {j.error}</td>
                </tr>
              ))}
              {errs.events.map((e, i) => (
                <tr key={`e${i}`} className="bg-bg">
                  <td className="p-3 text-muted">{new Date(e.at).toLocaleString()}</td>
                  <td className="p-3">{e.action}</td>
                  <td className="p-3 text-muted">{e.target}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
