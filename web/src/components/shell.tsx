"use client";
import { Activity, BarChart3, Coins, CreditCard, Download, FolderOpen, LayoutDashboard, LogOut, Palette, ShieldCheck, Upload, User as UserIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError, type User } from "@/lib/api";
import { Logo } from "./logo";
import { ThemeToggle } from "./theme-toggle";
import { Spinner } from "./ui";

type Session = { user: User; credits: { balance: number; held: number; available: number }; refresh: () => void };
const Ctx = createContext<Session | null>(null);
export const useSession = () => useContext(Ctx) as Session;

const NAV = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/upload", label: "Upload", icon: Upload },
  { href: "/projects", label: "Projects", icon: FolderOpen },
  { href: "/exports", label: "Exports", icon: Download },
  { href: "/usage", label: "Usage", icon: BarChart3 },
  { href: "/billing", label: "Billing", icon: CreditCard },
  { href: "/settings/brand", label: "Brand", icon: Palette },
  { href: "/settings/account", label: "Account", icon: UserIcon },
];

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const path = usePathname();
  const [s, setS] = useState<Omit<Session, "refresh"> | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let live = true;
    Promise.all([api<User>("/me"), api<Session["credits"]>("/credits")])
      .then(([user, credits]) => live && setS({ user, credits }))
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401) router.replace(`/login?next=${encodeURIComponent(path)}`);
      });
    return () => {
      live = false;
    };
  }, [router, path, tick]);

  if (!s) {
    return (
      <div className="grid min-h-screen place-items-center">
        <Spinner label="Loading…" />
      </div>
    );
  }

  const logout = async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  };

  return (
    <Ctx.Provider value={{ ...s, refresh: () => setTick((t) => t + 1) }}>
      <div className="flex min-h-screen">
        <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-surface/60 p-4 md:flex">
          <Logo href="/dashboard" />
          <nav className="mt-8 space-y-1" aria-label="Main">
            {[...NAV, ...(s.user.role === "admin" || s.user.role === "support" ? [{ href: "/admin", label: "Admin", icon: Activity }, { href: "/admin/billing", label: "Admin billing", icon: ShieldCheck }] : [])].map(({ href, label, icon: Icon }) => {
              const active = path === href || (href !== "/dashboard" && href !== "/admin" && path.startsWith(href));
              return (
                <Link
                  key={href}
                  href={href}
                  className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition ${
                    active ? "bg-accent/10 text-text" : "text-muted hover:bg-surface-2 hover:text-text"
                  }`}
                >
                  <Icon className={`size-4 ${active ? "text-accent" : ""}`} aria-hidden />
                  {label}
                </Link>
              );
            })}
          </nav>
          <div className="mt-auto space-y-3">
            <div className="rounded-lg border border-border bg-bg p-3" data-testid="credits">
              <div className="flex items-center gap-2 text-xs text-muted">
                <Coins className="size-3.5 text-accent-2" aria-hidden /> Credits
              </div>
              <div className="mt-1 text-lg font-semibold tabular-nums">{s.credits.available}</div>
              {s.credits.held > 0 && <div className="text-xs text-faint">{s.credits.held} reserved for running jobs</div>}
            </div>
            <div className="truncate text-xs text-faint" title={s.user.email}>{s.user.display_name || s.user.email}</div>
            <div className="flex items-center justify-between">
              <button onClick={logout} className="flex items-center gap-2 text-sm text-muted hover:text-text">
                <LogOut className="size-4" aria-hidden /> Sign out
              </button>
              <ThemeToggle />
            </div>
          </div>
        </aside>
        <main className="min-w-0 flex-1">
          <div className="flex items-center justify-between border-b border-border px-4 py-3 md:hidden">
            <Logo href="/dashboard" />
            <div className="flex items-center gap-3"><span className="text-sm tabular-nums text-muted">{s.credits.available} credits</span><ThemeToggle /></div>
          </div>
          <div className="mx-auto max-w-6xl p-4 md:p-8">{children}</div>
          <nav className="fixed inset-x-0 bottom-0 flex justify-around border-t border-border bg-surface p-2 md:hidden" aria-label="Main mobile">
            {NAV.slice(0, 4).map(({ href, icon: Icon, label }) => (
              <Link key={href} href={href} aria-label={label} className={path.startsWith(href) ? "text-accent" : "text-muted"}>
                <Icon className="size-5" />
              </Link>
            ))}
          </nav>
        </main>
      </div>
    </Ctx.Provider>
  );
}

export function PageHeader({ title, sub, action }: { title: string; sub?: string; action?: ReactNode }) {
  return (
    <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-sm text-muted">{sub}</p>}
      </div>
      {action}
    </div>
  );
}
