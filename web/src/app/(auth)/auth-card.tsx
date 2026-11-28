"use client";
import type { ReactNode } from "react";
import { Logo } from "@/components/logo";

export function AuthCard({ title, sub, children, footer }: { title: string; sub?: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="grid-glow grid min-h-screen place-items-center px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex justify-center"><Logo /></div>
        <div className="rounded-2xl border border-border bg-surface p-6 shadow-2xl shadow-black/40">
          <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
          {sub && <p className="mt-1 text-sm text-muted">{sub}</p>}
          <div className="mt-6">{children}</div>
        </div>
        {footer && <div className="mt-6 text-center text-sm text-muted">{footer}</div>}
      </div>
    </div>
  );
}

export function queryParam(name: string): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(name);
}

export function safeNext(): string {
  const n = queryParam("next");
  return n && n.startsWith("/") && !n.startsWith("//") ? n : "/dashboard"; // never redirect off-site
}
