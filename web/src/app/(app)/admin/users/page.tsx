"use client";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Empty, Field, Notice, Spinner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AdminTabs } from "../admin-tabs";

type Row = { id: string; email: string; display_name: string | null; role: string; email_verified: boolean; status: string; created_at: string };

export default function AdminUsers() {
  const { user } = useSession();
  const [q, setQ] = useState("");
  const [data, setData] = useState<{ total: number; items: Row[] } | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const isAdmin = user.role === "admin";

  const load = useCallback((query: string) => {
    api<{ total: number; items: Row[] }>(`/admin/users?limit=100${query ? `&q=${encodeURIComponent(query)}` : ""}`).then(setData).catch(() => {});
  }, []);
  useEffect(() => { const t = setTimeout(() => load(q), 250); return () => clearTimeout(t); }, [q, load]);

  if (user.role !== "admin" && user.role !== "support") return <Empty title="Admins only" />;

  const act = async (u: Row, path: string, body: object, done: string) => {
    try { await api(`/admin/users/${u.id}/${path}`, { json: body }); setMsg({ tone: "ok", text: done }); load(q); }
    catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Failed." }); }
  };

  return (
    <>
      <PageHeader title="Users" sub={data ? `${data.total} accounts` : undefined} />
      <AdminTabs />
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <div className="mb-4 max-w-sm"><Field label="Search by email" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      {!data ? <Spinner /> : data.items.length === 0 ? <Empty title="No users match" /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface text-left text-xs text-faint"><tr>
              <th className="p-3">Email</th><th className="p-3">Role</th><th className="p-3">Status</th><th className="p-3">Joined</th><th className="p-3" /></tr></thead>
            <tbody className="divide-y divide-border">
              {data.items.map((u) => (
                <tr key={u.id} className="bg-bg">
                  <td className="p-3">{u.email}{!u.email_verified && <span className="ml-2 text-xs text-faint">unverified</span>}</td>
                  <td className="p-3">
                    {isAdmin && u.id !== user.id ? (
                      <select aria-label={`Role for ${u.email}`} value={u.role} className="rounded-md border border-border bg-surface px-2 py-1"
                        onChange={(e) => act(u, "role", { role: e.target.value }, `${u.email} is now ${e.target.value}.`)}>
                        <option value="user">user</option><option value="support">support</option><option value="admin">admin</option>
                      </select>
                    ) : u.role}
                  </td>
                  <td className="p-3"><Badge tone={u.status === "active" ? "ok" : "danger"}>{u.status}</Badge></td>
                  <td className="p-3 text-muted">{new Date(u.created_at).toLocaleDateString()}</td>
                  <td className="p-3 text-right">
                    {isAdmin && u.id !== user.id && (u.status === "active"
                      ? <Button variant="ghost" onClick={() => confirm(`Suspend ${u.email}? They are signed out everywhere.`) && act(u, "status", { status: "suspended" }, `${u.email} suspended.`)}>Suspend</Button>
                      : <Button variant="ghost" onClick={() => act(u, "status", { status: "active" }, `${u.email} reactivated.`)}>Reactivate</Button>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
