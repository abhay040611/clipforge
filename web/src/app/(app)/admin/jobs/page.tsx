"use client";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Empty, Notice, Select, Spinner } from "@/components/ui";
import { api, ApiError, type Job } from "@/lib/api";
import { AdminTabs } from "../admin-tabs";

type Row = Job & { email: string };
const TONE: Record<string, "ok" | "danger" | "warn" | "neutral"> = { succeeded: "ok", failed: "danger", running: "warn", queued: "neutral", cancelled: "neutral" };

export default function AdminJobs() {
  const { user } = useSession();
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);

  const load = useCallback(() => {
    api<Row[]>(`/admin/jobs?limit=200${status ? `&status=${status}` : ""}`).then(setRows).catch(() => {});
  }, [status]);
  useEffect(load, [load]);

  if (user.role !== "admin" && user.role !== "support") return <Empty title="Admins only" />;

  const cancel = async (j: Row) => {
    try { await api(`/admin/jobs/${j.id}/cancel`, { method: "POST" }); setMsg({ tone: "ok", text: "Cancel requested." }); load(); }
    catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Failed." }); }
  };

  return (
    <>
      <PageHeader title="Jobs" sub="Every user's jobs, newest first." />
      <AdminTabs />
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <div className="mb-4 max-w-xs">
        <Select label="Status" value={status} onChange={setStatus}
          options={{ "": "All", queued: "Queued", running: "Running", failed: "Failed", succeeded: "Succeeded", cancelled: "Cancelled" }} />
      </div>
      {!rows ? <Spinner /> : rows.length === 0 ? <Empty title="No jobs" /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface text-left text-xs text-faint"><tr>
              <th className="p-3">Created</th><th className="p-3">User</th><th className="p-3">Kind</th><th className="p-3">Status</th>
              <th className="p-3">Progress</th><th className="p-3">Error</th><th className="p-3" /></tr></thead>
            <tbody className="divide-y divide-border">
              {rows.map((j) => (
                <tr key={j.id} className="bg-bg">
                  <td className="p-3 text-muted">{new Date(j.created_at).toLocaleString()}</td>
                  <td className="p-3">{j.email}</td>
                  <td className="p-3">{j.kind}</td>
                  <td className="p-3"><Badge tone={TONE[j.status]}>{j.status}</Badge></td>
                  <td className="p-3 tabular-nums">{Math.round(j.progress * 100)}%{j.stage && <span className="ml-1 text-xs text-faint">{j.stage}</span>}</td>
                  <td className="p-3 text-muted">{j.error_code}</td>
                  <td className="p-3 text-right">{user.role === "admin" && (j.status === "queued" || j.status === "running") && <Button variant="ghost" onClick={() => cancel(j)}>Cancel</Button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
