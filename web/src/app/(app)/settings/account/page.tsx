"use client";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Button, Card, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

type Msg = { tone: "ok" | "danger"; text: string } | null;
type Sess = { id: string; current: boolean; created_at: string; expires_at: string; ip: string | null; user_agent: string | null };

function device(ua: string | null): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

export default function Account() {
  const router = useRouter();
  const { user, refresh } = useSession();
  const [name, setName] = useState(user.display_name || "");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [del, setDel] = useState({ password: "", confirm: "" });
  const [msg, setMsg] = useState<Record<string, Msg>>({});
  const err = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong.");
  const [sessions, setSessions] = useState<Sess[] | null>(null);
  const loadSessions = useCallback(() => { api<Sess[]>("/me/sessions").then(setSessions).catch(() => {}); }, []);
  useEffect(loadSessions, [loadSessions]);
  const revoke = async (s: Sess) => {
    try {
      await api(`/me/sessions/${s.id}`, { method: "DELETE" });
      if (s.current) { router.replace("/login"); return; }
      loadSessions();
    } catch (e) { setMsg({ ...msg, sess: { tone: "danger", text: err(e) } }); }
  };

  const saveName = async () => {
    try { await api("/me", { method: "PATCH", json: { display_name: name } }); refresh(); setMsg({ ...msg, name: { tone: "ok", text: "Saved." } }); }
    catch (e) { setMsg({ ...msg, name: { tone: "danger", text: err(e) } }); }
  };
  const savePw = async () => {
    try { await api("/me/password", { json: pw }); setPw({ current_password: "", new_password: "" }); setMsg({ ...msg, pw: { tone: "ok", text: "Password changed. Other devices were signed out." } }); }
    catch (e) { setMsg({ ...msg, pw: { tone: "danger", text: err(e) } }); }
  };
  const remove = async () => {
    try { await api("/me", { method: "DELETE", json: { password: del.password || null, confirm: del.confirm } }); router.replace("/"); }
    catch (e) { setMsg({ ...msg, del: { tone: "danger", text: err(e) } }); }
  };

  return (
    <>
      <PageHeader title="Account" sub={user.email} />
      <div className="grid max-w-3xl gap-6">
        <Card className="space-y-4">
          <h2 className="font-medium">Profile</h2>
          {msg.name && <Notice tone={msg.name.tone}>{msg.name.text}</Notice>}
          <Field label="Display name" value={name} onChange={(e) => setName(e.target.value)} />
          <Button variant="secondary" onClick={saveName}>Save</Button>
        </Card>
        {user.has_password && (
          <Card className="space-y-4">
            <h2 className="font-medium">Password</h2>
            {msg.pw && <Notice tone={msg.pw.tone}>{msg.pw.text}</Notice>}
            <Field label="Current password" type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} />
            <Field label="New password" type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} />
            <Button variant="secondary" onClick={savePw}>Change password</Button>
          </Card>
        )}
        <Card className="space-y-4">
          <h2 className="font-medium">Signed-in devices</h2>
          {msg.sess && <Notice tone={msg.sess.tone}>{msg.sess.text}</Notice>}
          {!sessions ? <p className="text-sm text-muted">Loading…</p> : (
            <ul className="divide-y divide-border text-sm">
              {sessions.map((s) => (
                <li key={s.id} className="flex items-center justify-between gap-3 py-2">
                  <div>
                    <div>{device(s.user_agent)}{s.current && <span className="ml-2 text-xs text-accent">this device</span>}</div>
                    <div className="text-xs text-faint">signed in {new Date(s.created_at).toLocaleString()}{s.ip ? ` · ${s.ip}` : ""}</div>
                  </div>
                  <Button variant="ghost" onClick={() => revoke(s)}>{s.current ? "Sign out" : "Sign out device"}</Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card className="space-y-4 border-danger/30">
          <h2 className="font-medium text-danger">Delete account</h2>
          <p className="text-sm text-muted">Deletes your videos, clips and exports. Payment records are kept as the law requires, without your personal details.</p>
          {msg.del && <Notice tone={msg.del.tone}>{msg.del.text}</Notice>}
          {user.has_password && <Field label="Password" type="password" value={del.password} onChange={(e) => setDel({ ...del, password: e.target.value })} />}
          <Field label='Type "DELETE" to confirm' value={del.confirm} onChange={(e) => setDel({ ...del, confirm: e.target.value })} />
          <Button variant="danger" disabled={del.confirm !== "DELETE"} onClick={remove}>Delete my account</Button>
        </Card>
      </div>
    </>
  );
}
