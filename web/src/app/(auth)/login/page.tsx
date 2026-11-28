"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AuthCard, safeNext } from "../auth-card";

export default function Login() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [google, setGoogle] = useState(false);

  useEffect(() => {
    api<{ google: boolean }>("/auth/providers").then((p) => setGoogle(p.google)).catch(() => {});
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", { json: { email, password } });
      router.replace(safeNext());
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Try again.");
      setBusy(false);
    }
  };

  return (
    <AuthCard title="Welcome back" sub="Sign in to your ClipForge AI account."
      footer={<>New here? <Link href="/signup" className="text-accent hover:underline">Create an account</Link></>}>
      <form onSubmit={submit} className="space-y-4">
        {error && <Notice tone="danger">{error}</Notice>}
        <Field label="Email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        <Field label="Password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" loading={busy} className="w-full">Sign in</Button>
        <div className="text-right text-xs"><Link href="/forgot-password" className="text-muted hover:text-text">Forgot password?</Link></div>
      </form>
      {google && (
        <>
          <div className="my-5 flex items-center gap-3 text-xs text-faint"><span className="h-px flex-1 bg-border" />or<span className="h-px flex-1 bg-border" /></div>
          <a href="/api/v1/auth/google/start" className="flex w-full items-center justify-center rounded-lg border border-border bg-surface-2 px-4 py-2 text-sm hover:border-border-strong">
            Continue with Google
          </a>
        </>
      )}
    </AuthCard>
  );
}
