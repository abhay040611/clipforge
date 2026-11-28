"use client";
import { FolderOpen, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Button, Empty, LinkButton, Spinner } from "@/components/ui";
import { api, type Project } from "@/lib/api";

export default function Projects() {
  const [rows, setRows] = useState<Project[] | null>(null);
  const load = () => api<Project[]>("/projects").then(setRows).catch(() => setRows([]));
  useEffect(() => { load(); }, []);

  const remove = async (p: Project) => {
    if (!confirm(`Delete "${p.name}" and its videos? This can't be undone.`)) return;
    await api(`/projects/${p.id}`, { method: "DELETE" });
    load();
  };

  return (
    <>
      <PageHeader title="Projects" sub="Every video you've uploaded, newest first."
        action={<LinkButton href="/upload"><Upload className="size-4" aria-hidden /> Upload</LinkButton>} />
      {rows === null ? <Spinner /> : rows.length === 0 ? (
        <Empty title="No projects yet"><Link href="/upload" className="text-accent hover:underline">Upload your first video</Link></Empty>
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface">
          {rows.map((p) => (
            <li key={p.id} className="flex items-center justify-between gap-4 px-4 py-3">
              <Link href={`/projects/${p.id}`} className="flex min-w-0 items-center gap-3 hover:text-accent">
                <FolderOpen className="size-4 shrink-0 text-faint" aria-hidden />
                <span className="truncate">{p.name}</span>
              </Link>
              <div className="flex items-center gap-4 text-xs text-faint">
                <span>{new Date(p.created_at).toLocaleDateString()}</span>
                <Button variant="ghost" onClick={() => remove(p)} aria-label={`Delete ${p.name}`}><Trash2 className="size-4" /></Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
