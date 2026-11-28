"use client";
// Live job progress: Server-Sent Events from /jobs/{id}/events, with polling as a fallback
// (e.g. when a proxy buffers the stream). Progress values come from the worker, never simulated.
import { useEffect, useState } from "react";
import { api, type Job } from "./api";

const TERMINAL = new Set(["succeeded", "failed", "cancelled"]);

export function useJob(jobId: string | null | undefined): Job | null {
  const [job, setJob] = useState<Job | null>(null);

  useEffect(() => {
    if (!jobId) return;
    let stopped = false;
    let es: EventSource | null = null;
    let poll: ReturnType<typeof setInterval> | null = null;

    const refresh = async () => {
      try {
        const j = await api<Job>(`/jobs/${jobId}`);
        if (stopped) return;
        setJob(j);
        if (TERMINAL.has(j.status)) cleanup();
      } catch {
        /* transient; next tick retries */
      }
    };
    const cleanup = () => {
      es?.close();
      if (poll) clearInterval(poll);
    };

    refresh();
    try {
      es = new EventSource(`/api/v1/jobs/${jobId}/events`);
      es.addEventListener("progress", (e) => {
        const d = JSON.parse((e as MessageEvent).data) as { stage: string; progress: number | null };
        setJob((j) => (j ? { ...j, stage: d.stage, progress: d.progress ?? j.progress, status: j.status === "queued" && d.stage !== "queued" ? "running" : j.status } : j));
      });
      es.addEventListener("end", (e) => {
        setJob(JSON.parse((e as MessageEvent).data) as Job);
        cleanup();
      });
      es.onerror = () => {
        es?.close();
        es = null;
      };
    } catch {
      es = null;
    }
    poll = setInterval(refresh, 2500); // safety net, also catches status changes SSE events don't carry
    return () => {
      stopped = true;
      cleanup();
    };
  }, [jobId]);

  return job;
}

export function isDone(j: Job | null) {
  return !!j && TERMINAL.has(j.status);
}

export const STAGE_LABELS: Record<string, string> = {
  queued: "Waiting for a worker",
  download: "Fetching your video",
  transcribe: "Transcribing speech",
  silences: "Finding pauses",
  load: "Reading the transcript",
  detect: "Finding the best moments",
  prepare: "Preparing",
  framing: "Tracking faces",
  render: "Rendering",
  succeeded: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};
