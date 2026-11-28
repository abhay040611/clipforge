"use client";
import { CircleCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AuthCard } from "../auth-card";

export default function Signup() {
  const [form, setForm] = useState({ display_name: "", email: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/signup", { json: { ...form, display_name: form.display_name || null } });
      setSent(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  if (sent) {
    return (
      <AuthCard title="Check your email" footer={<Link href="/login" className="text-accent hover:underline">Back to sign in</Link>}>
        <div className="flex gap-3 text-sm text-muted">
          <CircleCheck className="size-5 shrink-0 text-ok" aria-hidden />
          <p>We sent a confirmation link to <span className="text-text">{form.email}</span>. Open it to activate your account and get your free credits.</p>
        </div>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Create your account" sub="30 free credits when you confirm your email."
      footer={<>Already have an account? <Link href="/login" className="text-accent hover:underline">Sign in</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Notice tone="danger">{error}</Notice>}
        <Field label="Name (optional)" autoComplete="name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
        <Field label="Email" type="email" autoComplete="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        <Field label="Password" type="password" autoComplete="new-password" required minLength={10} hint="At least 10 characters, not a common password."
          value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        <Button type="submit" loading={busy} className="w-full">Create account</Button>
      </form>
    </AuthCard>
  );
}
