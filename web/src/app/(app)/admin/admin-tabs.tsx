"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";

const TABS = [
  { href: "/admin", label: "Overview" },
  { href: "/admin/users", label: "Users" },
  { href: "/admin/jobs", label: "Jobs" },
  { href: "/admin/billing", label: "Billing" },
];

export function AdminTabs() {
  const path = usePathname();
  return (
    <nav className="mb-6 flex gap-1 border-b border-border text-sm" aria-label="Admin sections">
      {TABS.map((t) => (
        <Link key={t.href} href={t.href}
          className={`-mb-px border-b-2 px-3 py-2 ${path === t.href ? "border-accent text-text" : "border-transparent text-muted hover:text-text"}`}>
          {t.label}
        </Link>
      ))}
    </nav>
  );
}
