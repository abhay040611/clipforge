"use client";
import { CircleAlert, CircleCheck, Download } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Empty, Spinner } from "@/components/ui";
import { api, fmtTime, type ExportRow } from "@/lib/api";

export default function Exports() {
  const [rows, setRows] = useState<ExportRow[] | null>(null);
  useEffect(() => { api<ExportRow[]>("/exports").then(setRows).catch(() => setRows([])); }, []);

  return (
    <>
      <PageHeader title="Exports" sub="Finished clips, ready to download. Download links expire after 15 minutes; reload to refresh them." />
      {rows === null ? <Spinner /> : rows.length === 0 ? <Empty title="No exports yet" /> : (
        <div className="overflow-hidden rounded-xl border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface text-left text-xs text-faint">
              <tr><th className="p-3">Clip</th><th className="p-3">Version</th><th className="p-3">Format</th><th className="p-3">Length</th><th className="p-3">QC</th><th className="p-3" /></tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((e) => (
                <tr key={e.id} className="bg-bg">
                  <td className="p-3"><Link href={`/clips/${e.clip_id}`} className="hover:text-accent">{e.title || "Clip"}</Link></td>
                  <td className="p-3 text-muted">v{e.version}</td>
                  <td className="p-3 text-muted">{e.aspect} · {e.resolution}</td>
                  <td className="p-3 tabular-nums text-muted">{e.duration_s ? fmtTime(e.duration_s) : "–"}</td>
                  <td className="p-3">{e.qc_passed ? <CircleCheck className="size-4 text-ok" aria-label="QC passed" /> : <CircleAlert className="size-4 text-warn" aria-label="QC issues" />}</td>
                  <td className="p-3 text-right">{e.url && <a href={e.url} className="inline-flex items-center gap-1 text-accent hover:underline"><Download className="size-4" aria-hidden /> MP4</a>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
