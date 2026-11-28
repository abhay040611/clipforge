"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Notice, Spinner } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { AuthCard, queryParam } from "../auth-card";

export default function VerifyEmail() {
  const [state, setState] = useState<"working" | "ok" | "error">("working");
  const [msg, setMsg] = useState("");
  const sent = useRef(false); // the token is single-use: never send it twice (React dev runs effects twice)

  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    (async () => {
      const token = queryParam("token");
      if (!token) throw new Error("This link is missing its token.");
      await api("/auth/verify-email", { json: { token } });
    })().then(
      () => setState("ok"),
      (e) => {
        setState("error");
        setMsg(e instanceof ApiError || e instanceof Error ? e.message : "Couldn't verify right now.");
      },
    );
  }, []);

  return (
    <AuthCard title="Confirm your email">
      {state === "working" && <Spinner label="Confirming…" />}
      {state === "ok" && (
        <div className="space-y-4">
          <Notice tone="ok">Your email is confirmed and your free credits are ready.</Notice>
          <Link href="/login" className="block text-center text-sm text-accent hover:underline">Sign in</Link>
        </div>
      )}
      {state === "error" && <Notice tone="danger">{msg}</Notice>}
    </AuthCard>
  );
}
