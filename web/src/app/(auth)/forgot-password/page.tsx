"use client";
import Link from "next/link";
import { useState } from "react";
import { Button, Field, Notice } from "@/components/ui";
import { api } from "@/lib/api";
import { AuthCard } from "../auth-card";

export default function Forgot() {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await api("/auth/forgot-password", { json: { email } }).catch(() => {});
    setDone(true);
    setBusy(false);
  };

  return (
    <AuthCard title="Reset your password" footer={<Link href="/login" className="text-accent hover:underline">Back to sign in</Link>}>
      {done ? (
        <Notice tone="ok">If an account exists for that email, a reset link is on its way. It expires in 30 minutes.</Notice>
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <Button type="submit" loading={busy} className="w-full">Send reset link</Button>
        </form>
      )}
    </AuthCard>
  );
}
