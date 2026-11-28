"use client";
import { ArrowRight, Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Badge, Card, Empty, LinkButton, Progress, Spinner, Stat } from "@/components/ui";
import { api, fmtTime, type ExportRow } from "@/lib/api";
import { STAGE_LABELS } from "@/lib/jobs";

type Dash = {
  videos_processed: number;
  source_minutes: number;
  clips: number;
  exports: number;
  credits: { balance: number; held: number; available: number };
  active_jobs: { id: string; kind: string; status: string; stage: string | null; progress: number; project_id: string | null }[];
  recent_projects: { id: string; name: string; created_at: string }[];
  recent_exports: ExportRow[];
};

const KIND: Record<string, string> = { analyze: "Analyzing", moments: "Finding moments", edit: "Editing clip", export: "Exporting", render: "Rendering" };

export default function Dashboard() {
  const [d, setD] = useState<Dash | null>(null);

  useEffect(() => {
    let live = true;
    const load = () => api<Dash>("/dashboard").then((x) => live && setD(x)).catch(() => {});
    load();
    const t = setInterval(load, 4000); // active jobs update while you watch
    return () => {
      live = false;
      clearInterval(t);
    };
  }, []);

  if (!d) return <Spinner label="Loading your dashboard…" />;
  return (
    <>
      <PageHeader title="Dashboard" sub="Your videos, clips and credits at a glance."
        action={<LinkButton href="/upload"><Upload className="size-4" aria-hidden /> Upload video</LinkButton>} />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Videos processed" value={d.videos_processed} sub={`${d.source_minutes} min of footage`} />
        <Stat label="Clips made" value={d.clips} />
        <Stat label="Exports" value={d.exports} />
        <Stat label="Credits left" value={d.credits.available} sub={d.credits.held ? `${d.credits.held} reserved` : "1 credit ≈ 1 minute"} />
      </div>

      <div className="mt-8 grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <h2 className="font-medium">Processing now</h2>
          <div className="mt-4 space-y-4">
            {d.active_jobs.length === 0 && <p className="text-sm text-muted">Nothing running.</p>}
            {d.active_jobs.map((j) => (
              <Link key={j.id} href={j.project_id ? `/projects/${j.project_id}` : "/projects"} className="block rounded-lg border border-border p-3 hover:border-border-strong">
                <div className="mb-2 flex items-center justify-between text-sm">
                  <span>{KIND[j.kind] || j.kind}</span>
                  <Badge tone={j.status === "running" ? "accent" : "neutral"}>{j.status}</Badge>
                </div>
                <Progress value={j.progress} label={STAGE_LABELS[j.stage || "queued"] || j.stage || ""} />
              </Link>
            ))}
          </div>
        </Card>
        <Card>
          <h2 className="font-medium">Recent projects</h2>
          <ul className="mt-4 space-y-2">
            {d.recent_projects.length === 0 && <li className="text-sm text-muted">No projects yet.</li>}
            {d.recent_projects.map((p) => (
              <li key={p.id}>
                <Link href={`/projects/${p.id}`} className="flex items-center justify-between rounded-lg px-2 py-1.5 text-sm hover:bg-surface-2">
                  <span className="truncate">{p.name}</span>
                  <ArrowRight className="size-3.5 text-faint" aria-hidden />
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <h2 className="mt-10 font-medium">Latest exports</h2>
      <div className="mt-4">
        {d.recent_exports.length === 0 ? (
          <Empty title="No exports yet">Upload a video and your first clips will show up here.</Empty>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {d.recent_exports.map((e) => (
              <Link key={e.id} href={`/clips/${e.clip_id}`} className="group overflow-hidden rounded-xl border border-border bg-surface hover:border-border-strong">
                {/* eslint-disable-next-line @next/next/no-img-element -- short-lived signed storage URLs: nothing for next/image to cache */}
                {e.thumbnail_url && <img src={e.thumbnail_url} alt="" className="aspect-[9/16] w-full object-cover" />}
                <div className="p-2 text-xs">
                  <div className="truncate">{e.title || "Clip"}</div>
                  <div className="text-faint">{e.aspect} · {e.duration_s ? fmtTime(e.duration_s) : ""}</div>
                </div>
              </Link>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
