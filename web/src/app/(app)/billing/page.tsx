"use client";
import { Check, CreditCard, FileText } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Card, Notice, Spinner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

type Price = { provider: "razorpay" | "stripe"; interval: "month" | "year"; currency: string; amount_minor: number; available: boolean };
type Plan = { code: string; name: string; monthly_credits: number; limits: { max_source_minutes: number; max_clips_per_job: number }; prices: Price[] };
type Sub = { plan: { code: string; name: string; monthly_credits: number }; subscription: null | { provider: string; status: string; cancel_at_period_end: boolean; current_period_end: string | null }; pending_checkout: boolean };
type Invoice = { id: string; number: string; amount_minor: number; currency: string; issued_at: string };

declare global { interface Window { Razorpay?: new (o: Record<string, unknown>) => { open: () => void } } }

const money = (minor: number, cur: string) => new Intl.NumberFormat(cur === "INR" ? "en-IN" : "en-US", { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(minor / 100);

function loadRazorpay(): Promise<void> {
  return new Promise((ok, fail) => {
    if (window.Razorpay) return ok();
    const s = document.createElement("script");
    s.src = "https://checkout.razorpay.com/v1/checkout.js";
    s.onload = () => ok();
    s.onerror = () => fail(new Error("Couldn't load Razorpay checkout."));
    document.body.appendChild(s);
  });
}

export default function Billing() {
  const { refresh, user } = useSession();
  const [plans, setPlans] = useState<Plan[] | null>(null);
  const [providersOn, setProvidersOn] = useState<Record<string, boolean>>({});
  const [sub, setSub] = useState<Sub | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [interval, setInterval_] = useState<"month" | "year">("month");
  const [provider, setProvider] = useState<"razorpay" | "stripe">("razorpay");
  const [busy, setBusy] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger" | "warn" | "info"; text: string } | null>(null);

  const load = useCallback(() => {
    Promise.all([api<{ plans: Plan[]; providers: Record<string, boolean> }>("/billing/plans"), api<Sub>("/billing/subscription"), api<Invoice[]>("/billing/invoices")])
      .then(([p, s, i]) => { setPlans(p.plans); setProvidersOn(p.providers); setSub(s); setInvoices(i); });
  }, []);
  useEffect(load, [load]);

  // After checkout we wait for the provider's confirmation (webhook). The browser never activates a plan itself.
  useEffect(() => {
    const returned = typeof window !== "undefined" && new URLSearchParams(window.location.search).get("checkout") === "done";
    if (!waiting && !returned) return;
    let n = 0;
    const t = setInterval(() => {
      n += 1;
      api<Sub>("/billing/subscription").then((s) => {
        setSub(s);
        if (s.subscription?.status === "active") {
          clearInterval(t); setWaiting(false); refresh(); load();
          setMsg({ tone: "ok", text: `You're on ${s.plan.name}. Your credits have been added.` });
        } else if (n > 40) {
          clearInterval(t); setWaiting(false);
          setMsg({ tone: "info", text: "Payment received by the provider? Your plan activates as soon as they confirm it, usually within a minute. You can leave this page." });
        }
      });
    }, 3000);
    return () => clearInterval(t);
  }, [waiting]); // eslint-disable-line react-hooks/exhaustive-deps

  const subscribe = async (plan: Plan) => {
    setBusy(plan.code); setMsg(null);
    try {
      const r = await api<Record<string, unknown>>("/billing/checkout", { json: { plan: plan.code, interval, provider } });
      if (r.provider === "stripe") { window.location.assign(String(r.url)); return; }
      await loadRazorpay();
      new window.Razorpay!({
        key: r.key_id, subscription_id: r.subscription_id, name: r.name, description: r.description, prefill: r.prefill,
        theme: { color: "#6a46f5" },
        handler: () => { setWaiting(true); setMsg({ tone: "info", text: "Payment submitted. Waiting for Razorpay to confirm…" }); },
      }).open();
    } catch (e) {
      setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : (e as Error).message });
    } finally { setBusy(null); }
  };
  const change = async (plan: Plan) => {
    setBusy(plan.code); setMsg(null);
    try {
      const r = await api<{ effective: string }>("/billing/change-plan", { json: { plan: plan.code, interval } });
      setMsg({ tone: "ok", text: `Plan change requested: takes effect ${r.effective === "now" ? "now (prorated)" : "at your next renewal"}.` });
    } catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't change plan." }); }
    finally { setBusy(null); }
  };
  const cancel = async () => {
    if (!confirm("Cancel your subscription at the end of this billing period? You keep your remaining credits.")) return;
    try { await api("/billing/cancel", { method: "POST" }); load(); setMsg({ tone: "ok", text: "Your plan will end at the end of this billing period." }); }
    catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't cancel." }); }
  };

  if (!plans || !sub) return <Spinner label="Loading plans…" />;
  const active = sub.subscription;
  const anyProvider = providersOn.razorpay || providersOn.stripe;

  return (
    <>
      <PageHeader title="Plans & billing" sub="Credits are added only after the payment provider confirms your payment." />
      {msg && <div className="mb-6"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {!anyProvider && <div className="mb-6"><Notice tone="warn">Payments aren&apos;t set up on this server yet, so plans can&apos;t be bought.</Notice></div>}
      {waiting && <div className="mb-6"><Spinner label="Waiting for payment confirmation…" /></div>}

      <Card className="mb-8 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="text-xs uppercase tracking-wide text-faint">Current plan</div>
          <div className="mt-1 flex items-center gap-2 text-xl font-semibold" data-testid="current-plan">
            {sub.plan.name}
            {active && <Badge tone={active.status === "active" ? "ok" : "warn"}>{active.status.replace("_", " ")}</Badge>}
            {active?.cancel_at_period_end && <Badge tone="warn">ends {active.current_period_end ? new Date(active.current_period_end).toLocaleDateString() : "soon"}</Badge>}
          </div>
          {active?.status === "past_due" && <p className="mt-1 text-sm text-warn">Your last payment failed. The provider will retry; update your payment method with them to keep your plan.</p>}
          {sub.pending_checkout && !active && <p className="mt-1 text-sm text-muted">A checkout was started but not confirmed yet.</p>}
        </div>
        {active && !active.cancel_at_period_end && <Button variant="secondary" onClick={cancel}>Cancel plan</Button>}
      </Card>

      <div className="mb-6 flex flex-wrap items-center gap-4">
        <div className="inline-flex rounded-lg border border-border p-1" role="group" aria-label="Billing period">
          {(["month", "year"] as const).map((v) => (
            <button key={v} onClick={() => setInterval_(v)} className={`rounded-md px-3 py-1.5 text-sm ${interval === v ? "bg-surface-2 text-text" : "text-muted"}`}>
              {v === "month" ? "Monthly" : "Yearly (2 months free)"}
            </button>
          ))}
        </div>
        {!active && (
          <div className="inline-flex rounded-lg border border-border p-1" role="group" aria-label="Currency">
            <button onClick={() => setProvider("razorpay")} className={`rounded-md px-3 py-1.5 text-sm ${provider === "razorpay" ? "bg-surface-2 text-text" : "text-muted"}`}>₹ INR · Razorpay</button>
            <button onClick={() => setProvider("stripe")} className={`rounded-md px-3 py-1.5 text-sm ${provider === "stripe" ? "bg-surface-2 text-text" : "text-muted"}`}>$ USD · Stripe</button>
          </div>
        )}
      </div>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4" data-testid="plans">
        {plans.map((p) => {
          const price = p.prices.find((x) => x.provider === (active?.provider || provider) && x.interval === interval);
          const isCurrent = sub.plan.code === p.code;
          return (
            <Card key={p.code} className={`flex flex-col gap-4 ${isCurrent ? "border-accent" : ""}`}>
              <div>
                <div className="font-medium">{p.name}</div>
                <div className="mt-2 text-2xl font-semibold">
                  {p.code === "free" ? "Free" : price ? money(price.amount_minor, price.currency) : "–"}
                  {p.code !== "free" && price && <span className="text-sm font-normal text-muted">/{interval === "month" ? "mo" : "yr"}</span>}
                </div>
              </div>
              <ul className="space-y-1.5 text-sm text-muted">
                <li className="flex gap-2"><Check className="size-4 text-ok" />{p.code === "free" ? "30 credits when you sign up" : `${p.monthly_credits} credits a month`}</li>
                <li className="flex gap-2"><Check className="size-4 text-ok" />Videos up to {p.limits.max_source_minutes} min</li>
                <li className="flex gap-2"><Check className="size-4 text-ok" />Up to {p.limits.max_clips_per_job} clips per video</li>
              </ul>
              <div className="mt-auto">
                {isCurrent ? <Badge tone="accent">Current plan</Badge>
                  : p.code === "free" ? null
                  : active ? <Button variant="secondary" className="w-full" loading={busy === p.code} disabled={!price?.available} onClick={() => change(p)}>Switch to {p.name}</Button>
                  : <Button className="w-full" loading={busy === p.code} disabled={!price?.available || !user.email_verified} onClick={() => subscribe(p)} data-testid={`subscribe-${p.code}`}><CreditCard className="size-4" /> Choose {p.name}</Button>}
              </div>
            </Card>
          );
        })}
      </div>
      <p className="mt-3 text-xs text-faint">1 credit ≈ 1 minute of video analysed. Prices are set by the operator. Card details are entered on Razorpay&apos;s or Stripe&apos;s secure page, never on ClipForge AI.</p>

      <h2 className="mb-3 mt-10 font-medium">Invoices</h2>
      {invoices.length === 0 ? <p className="text-sm text-muted">No invoices yet.</p> : (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border">
          {invoices.map((i) => (
            <li key={i.id} className="flex items-center justify-between bg-surface px-4 py-3 text-sm">
              <span className="flex items-center gap-2"><FileText className="size-4 text-faint" />{i.number}</span>
              <span className="text-muted">{new Date(i.issued_at).toLocaleDateString()} · {money(i.amount_minor, i.currency)}</span>
              <a href={`/api/v1/billing/invoices/${i.id}`} target="_blank" rel="noreferrer" className="text-accent hover:underline">View</a>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
