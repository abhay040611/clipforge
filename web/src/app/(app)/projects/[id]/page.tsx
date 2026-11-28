"use client";
import { CircleAlert, CircleCheck, LoaderCircle, Quote, Scissors, WandSparkles } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Card, Empty, Notice, Progress, ScoreBar, Select, Spinner } from "@/components/ui";
import { api, ApiError, DIMENSION_LABELS, fmtTime, PRESETS, type Asset, type Candidate, type Job, type Project } from "@/lib/api";
import { isDone, STAGE_LABELS, useJob } from "@/lib/jobs";

type ClipRow = { id: string; candidate_id: string | null; current_version: number; exports: { qc_passed: boolean | null }[] };

function Step({ label, job, waiting }: { label: string; job: Job | null; waiting?: string }) {
  const icon = !job ? <span className="size-4 rounded-full border border-border" />
    : job.status === "succeeded" ? <CircleCheck className="size-4 text-ok" />
    : job.status === "failed" || job.status === "cancelled" ? <CircleAlert className="size-4 text-danger" />
    : <LoaderCircle className="size-4 animate-spin text-accent" />;
  return (
    <div className="flex-1 space-y-2 rounded-xl border border-border bg-surface p-4" data-testid={`step-${label}`}>
      <div className="flex items-center gap-2 text-sm font-medium">{icon} {label}</div>
      {job && !isDone(job) && <Progress value={job.progress} label={STAGE_LABELS[job.stage || "queued"] || job.stage || ""} />}
      {job?.status === "failed" && <p className="text-xs text-danger">{job.error}</p>}
      {job?.status === "succeeded" && <p className="text-xs text-muted">Done</p>}
      {!job && waiting && <p className="text-xs text-faint">{waiting}</p>}
    </div>
  );
}

function CandidateCard({ c, clip, onMake }: { c: Candidate; clip?: ClipRow; onMake: (c: Candidate, aspect: string) => Promise<string | null> }) {
  const [aspect, setAspect] = useState("9:16");
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const job = useJob(jobId);
  const clipId = (job?.status === "succeeded" && (job.result?.clip_id as string)) || clip?.id;

  const make = async () => {
    setError(null);
    try {
      setJobId(await onMake(c, aspect));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't start the edit.");
    }
  };

  return (
    <Card className="flex flex-col gap-4" >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge tone="accent">#{c.rank}</Badge>
            <Badge>{c.category.replaceAll("_", " ")}</Badge>
            <Badge tone={c.method === "llm" ? "info" : "neutral"}>{c.method === "llm" ? "AI" : "Heuristic"}</Badge>
            <span className="text-faint">{fmtTime(c.start)}–{fmtTime(c.end)} · {Math.round(c.end - c.start)}s</span>
          </div>
          <h3 className="mt-2 font-medium leading-snug">
            {c.title_is_quote !== false && <Quote className="mr-1 inline size-3.5 text-faint" aria-label="Quote" />}
            {c.title}
          </h3>
        </div>
        <div className="text-right">
          <div className="text-2xl font-semibold tabular-nums">{c.total_score.toFixed(1)}</div>
          <div className="text-[10px] text-faint">editorial estimate</div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-x-4 gap-y-2">
        {/* fixed order: the database (JSONB) doesn't keep key order */}
        {Object.keys(DIMENSION_LABELS).filter((k) => c.scores[k]).map((k) => (
          <ScoreBar key={k} label={DIMENSION_LABELS[k]} score={c.scores[k].score} rationale={c.scores[k].rationale} />
        ))}
      </div>

      {c.hooks.length > 0 && (
        <div>
          <div className="text-xs uppercase tracking-wide text-faint">Hooks</div>
          <ul className="mt-2 space-y-1.5">
            {c.hooks.slice(0, 3).map((h, i) => (
              <li key={i} className="text-sm">
                <span className="mr-2 text-xs text-faint">{h.style.replaceAll("_", " ")}</span>
                {h.is_quote ? <>“{h.text}”</> : <>{h.text} <span className="text-xs text-faint">(editor text)</span></>}
              </li>
            ))}
          </ul>
        </div>
      )}

      <button onClick={() => setOpen(!open)} className="self-start text-xs text-muted hover:text-text">
        {open ? "Hide" : "Show"} transcript{c.refinements.length ? " and edit notes" : ""}
      </button>
      {open && (
        <div className="space-y-2 rounded-lg bg-bg p-3 text-sm text-muted">
          <p>{c.transcript}</p>
          {c.refinements.map((r, i) => <p key={i} className="text-xs text-faint">• {r}</p>)}
        </div>
      )}

      <div className="mt-auto flex flex-wrap items-end gap-3 border-t border-border pt-4">
        {clipId ? (
          <Link href={`/clips/${clipId}`} className="inline-flex items-center gap-2 rounded-lg bg-ok/10 px-4 py-2 text-sm text-ok hover:bg-ok/20" data-testid="open-clip">
            <CircleCheck className="size-4" aria-hidden /> Open clip
          </Link>
        ) : job && !isDone(job) ? (
          <div className="w-full"><Progress value={job.progress} label={STAGE_LABELS[job.stage || "queued"] || "Editing"} /></div>
        ) : (
          <>
            <div className="w-28"><Select label="Format" value={aspect} onChange={setAspect} options={{ "9:16": "9:16", "1:1": "1:1", "16:9": "16:9", "4:5": "4:5" }} /></div>
            <Button onClick={make} data-testid="make-clip"><WandSparkles className="size-4" aria-hidden /> Make clip</Button>
          </>
        )}
        {(error || job?.status === "failed") && <div className="w-full"><Notice tone="danger">{error || job?.error}</Notice></div>}
      </div>
    </Card>
  );
}

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  const { refresh } = useSession();
  const [project, setProject] = useState<Project | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [cands, setCands] = useState<Candidate[] | null>(null);
  const [clips, setClips] = useState<ClipRow[]>([]);
  const [notFound, setNotFound] = useState(false);
  const [rerun, setRerun] = useState("podcast_viral");

  const load = useCallback(() => {
    Promise.all([
      api<Project>(`/projects/${id}`), api<Asset[]>(`/projects/${id}/assets`),
      api<Job[]>(`/jobs?project_id=${id}`), api<ClipRow[]>(`/clips?project_id=${id}`),
    ]).then(
      ([p, a, j, cl]) => { setProject(p); setAssets(a); setJobs(j); setClips(cl); },
      (e) => { if (e instanceof ApiError && e.status === 404) setNotFound(true); },
    );
  }, [id]);
  useEffect(load, [load]);

  const latest = (k: string) => jobs.find((j) => j.kind === k) || null;
  const analyze = useJob(latest("analyze")?.id);
  const moments = useJob(latest("moments")?.id);

  // when a step finishes, reload so the next step (chained on the server) and the candidates appear
  useEffect(() => {
    if (analyze?.status === "succeeded" && !latest("moments")) {
      const t = setInterval(load, 2000);
      return () => clearInterval(t);
    }
  }, [analyze?.status, jobs]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (moments?.status === "succeeded") {
      api<Candidate[]>(`/jobs/${moments.id}/candidates`).then(setCands);
      refresh();
    }
  }, [moments?.status, moments?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const source = useMemo(() => assets.find((a) => a.status === "validated"), [assets]);
  const clipFor = (cid: string) => clips.find((c) => c.candidate_id === cid);

  const makeClip = async (c: Candidate, aspect: string) => {
    const j = await api<Job>("/clips", { json: { candidate_id: c.id, aspect } });
    refresh();
    return j.id;
  };
  const findAgain = async () => {
    if (!source) return;
    await api("/jobs", { json: { kind: "moments", asset_id: source.id, preset: rerun, count: 6 } });
    setCands(null);
    load();
  };

  if (notFound) return <Empty title="Project not found">It may have been deleted, or it belongs to another account.</Empty>;
  if (!project) return <Spinner label="Loading project…" />;
  return (
    <>
      <PageHeader title={project.name} sub={source ? `${source.filename} · ${source.duration_s ? fmtTime(source.duration_s) : ""}` : "No video yet"} />
      <div className="flex flex-col gap-3 md:flex-row">
        <Step label="Upload" job={source ? ({ status: "succeeded" } as Job) : null} waiting="Waiting for upload" />
        <Step label="Transcribe" job={analyze} waiting="Starts after upload" />
        <Step label="Find moments" job={moments} waiting="Starts after transcription" />
      </div>
      {analyze?.status === "failed" && (
        <div className="mt-4"><Notice tone="danger">Transcription failed: {analyze.error}. Your credits were returned.</Notice></div>
      )}

      <div className="mt-10 flex flex-wrap items-end justify-between gap-4">
        <h2 className="flex items-center gap-2 text-lg font-medium"><Scissors className="size-5 text-accent" aria-hidden /> Clip candidates</h2>
        {moments && isDone(moments) && (
          <div className="flex items-end gap-2">
            <div className="w-48"><Select label="Try another style" value={rerun} onChange={setRerun} options={PRESETS} /></div>
            <Button variant="secondary" onClick={findAgain}>Find again</Button>
          </div>
        )}
      </div>
      {moments?.result?.warning ? <div className="mt-4"><Notice tone="warn">{String(moments.result.warning)}</Notice></div> : null}
      <div className="mt-4">
        {cands === null ? (
          moments?.status === "succeeded" ? <Spinner label="Loading candidates…" /> : <Empty title="Candidates appear here">The AI reads the full transcript first, so this takes a moment.</Empty>
        ) : cands.length === 0 ? (
          <Empty title="No complete moments found">Try a different style, or a longer video.</Empty>
        ) : (
          <div className="grid gap-4 lg:grid-cols-2" data-testid="candidates">
            {cands.map((c) => <CandidateCard key={c.id} c={c} clip={clipFor(c.id)} onMake={makeClip} />)}
          </div>
        )}
      </div>
    </>
  );
}
