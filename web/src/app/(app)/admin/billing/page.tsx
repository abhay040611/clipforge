"use client";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Empty, Notice, Spinner, Stat } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

type Summary = { active_subscriptions: Record<string, number>; past_due: number; revenue_30d_minor: Record<string, number>;
  refunded_minor: Record<string, number>; failed_payments_30d: number; webhooks_failed_unprocessed: number };
type Payment = { id: string; email: string; provider: string; provider_payment_id: string; amount_minor: number; currency: string;
  status: string; credits_granted: number; verified: boolean; created_at: string };

const money = (m: number, c: string) => new Intl.NumberFormat("en", { style: "currency", currency: c }).format(m / 100);

export default function AdminBilling() {
  const { user } = useSession();
  const [s, setS] = useState<Summary | null>(null);
  const [rows, setRows] = useState<Payment[]>([]);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const load = useCallback(() => {
    Promise.all([api<Summary>("/admin/billing/summary"), api<Payment[]>("/admin/payments")]).then(([a, b]) => { setS(a); setRows(b); }).catch(() => {});
  }, []);
  useEffect(load, [load]);

  if (user.role !== "admin" && user.role !== "support") return <Empty title="Admins only" />;
  if (!s) return <Spinner />;

  const refund = async (p: Payment) => {
    const reason = prompt(`Refund ${money(p.amount_minor, p.currency)} to ${p.email}? Reason (required):`);
    if (!reason) return;
    try {
      await api(`/admin/payments/${p.id}/refund`, { json: { reason } });
      setMsg({ tone: "ok", text: "Refund requested. Credits are removed when the provider confirms it." });
      load();
    } catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Refund failed." }); }
  };
  const sumBy = (o: Record<string, number>) => Object.entries(o).map(([c, m]) => money(m, c)).join(" · ") || "–";

  return (
    <>
      <PageHeader title="Billing (admin)" sub="Subscriptions, revenue and payments across all users." />
      {msg && <div className="mb-6"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Active subscriptions" value={Object.values(s.active_subscriptions).reduce((a, b) => a + b, 0)}
          sub={Object.entries(s.active_subscriptions).map(([k, v]) => `${k} ${v}`).join(" · ") || "none"} />
        <Stat label="Revenue (30 days)" value={<span className="text-base">{sumBy(s.revenue_30d_minor)}</span>} sub={`refunded ${sumBy(s.refunded_minor)}`} />
        <Stat label="Past due" value={s.past_due} sub={`${s.failed_payments_30d} failed payments in 30 days`} />
        <Stat label="Unprocessed webhooks" value={s.webhooks_failed_unprocessed} sub="should stay at 0" />
      </div>
      <h2 className="mb-3 mt-10 font-medium">Payments</h2>
      {rows.length === 0 ? <Empty title="No payments yet" /> : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface text-left text-xs text-faint"><tr>
              <th className="p-3">When</th><th className="p-3">User</th><th className="p-3">Provider</th><th className="p-3">Amount</th>
              <th className="p-3">Status</th><th className="p-3">Credits</th><th className="p-3" /></tr></thead>
            <tbody className="divide-y divide-border">
              {rows.map((p) => (
                <tr key={p.id} className="bg-bg">
                  <td className="p-3 text-muted">{new Date(p.created_at).toLocaleString()}</td>
                  <td className="p-3">{p.email}</td>
                  <td className="p-3 text-muted">{p.provider} <span className="text-faint">{p.provider_payment_id}</span></td>
                  <td className="p-3 tabular-nums">{money(p.amount_minor, p.currency)}</td>
                  <td className="p-3"><Badge tone={p.status === "captured" ? "ok" : p.status === "failed" ? "danger" : "warn"}>{p.status}</Badge>{p.verified && <span className="ml-1 text-xs text-faint">verified</span>}</td>
                  <td className="p-3 tabular-nums">{p.credits_granted}</td>
                  <td className="p-3 text-right">{user.role === "admin" && (p.status === "captured" || p.status === "partially_refunded") && <Button variant="ghost" onClick={() => refund(p)}>Refund</Button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
