"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Button, Card, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api";

type Msg = { tone: "ok" | "danger"; text: string } | null;

export default function Account() {
  const router = useRouter();
  const { user, refresh } = useSession();
  const [name, setName] = useState(user.display_name || "");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [del, setDel] = useState({ password: "", confirm: "" });
  const [msg, setMsg] = useState<Record<string, Msg>>({});
  const err = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong.");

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
