"use client";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Button, Card, Notice, Select, Spinner } from "@/components/ui";
import { api, ApiError, PRESETS } from "@/lib/api";

type Brand = { preset: string; aspect: string; caption_template: string; language_mode: string; captions: boolean };

const TEMPLATES = { bold_pop: "Bold pop (word by word)", clean_subtitle: "Clean subtitle", karaoke: "Karaoke", boxed: "Boxed", minimal: "Minimal" };

export default function BrandSettings() {
  const [b, setB] = useState<Brand | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<Brand>("/brand-kit").then(setB); }, []);

  const save = async () => {
    if (!b) return;
    setBusy(true);
    try {
      setB(await api<Brand>("/brand-kit", { method: "PUT", json: b }));
      setMsg({ tone: "ok", text: "Saved. New clips will use these defaults." });
    } catch (e) {
      setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't save." });
    } finally {
      setBusy(false);
    }
  };

  if (!b) return <Spinner />;
  return (
    <>
      <PageHeader title="Brand settings" sub="Defaults for every new clip. You can still change any clip individually." />
      <Card className="max-w-xl space-y-4">
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        <Select label="Default style" value={b.preset} onChange={(v) => setB({ ...b, preset: v })} options={PRESETS} />
        <Select label="Default format" value={b.aspect} onChange={(v) => setB({ ...b, aspect: v })}
          options={{ "9:16": "9:16 (Shorts, Reels, TikTok)", "1:1": "1:1 (feed)", "16:9": "16:9 (YouTube)", "4:5": "4:5 (portrait feed)" }} />
        <Select label="Caption style" value={b.caption_template} onChange={(v) => setB({ ...b, caption_template: v })} options={TEMPLATES} />
        <Select label="Caption script" value={b.language_mode} onChange={(v) => setB({ ...b, language_mode: v })}
          options={{ source: "As spoken (Hindi stays Devanagari)", hinglish_latin: "Hinglish in Latin script" }} />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={b.captions} onChange={(e) => setB({ ...b, captions: e.target.checked })} className="accent-[var(--accent)]" />
          Add captions (turn off if your videos already have them burned in)
        </label>
        <Button onClick={save} loading={busy}>Save defaults</Button>
      </Card>
    </>
  );
}
