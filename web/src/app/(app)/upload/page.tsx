"use client";
import { Film, Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Button, Card, Field, Notice, Progress, Select } from "@/components/ui";
import { api, ApiError, fmtBytes, PRESETS, type Project } from "@/lib/api";
import { uploadVideo } from "@/lib/upload";

const ACCEPT = ".mp4,.mov,.mkv,.webm,.m4v,.avi";

export default function UploadPage() {
  const router = useRouter();
  const { refresh, user } = useSession();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [preset, setPreset] = useState("podcast_viral");
  const [count, setCount] = useState("6");
  const [language, setLanguage] = useState("");
  const [progress, setProgress] = useState<{ value: number; note: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const abort = useRef<AbortController | null>(null);

  useEffect(() => {
    api<{ preset: string }>("/brand-kit").then((b) => setPreset(b.preset)).catch(() => {});
  }, []);

  const pick = (f: File | undefined) => {
    if (!f) return;
    setFile(f);
    setError(null);
    if (!name) setName(f.name.replace(/\.[^.]+$/, ""));
  };

  const start = async () => {
    if (!file) return;
    setError(null);
    abort.current = new AbortController();
    try {
      setProgress({ value: 0, note: "Creating project…" });
      const project = await api<Project>("/projects", { json: { name: name || file.name } });
      const asset = await uploadVideo(project.id, file, (value, note) => setProgress({ value, note }), abort.current.signal);
      setProgress({ value: 1, note: "Starting analysis…" });
      await api("/jobs", {
        json: { kind: "analyze", asset_id: asset.id, language: language || null,
                auto_moments: { preset, count: Number(count) } },
      });
      refresh();
      router.push(`/projects/${project.id}`);
    } catch (e) {
      setProgress(null);
      if (e instanceof DOMException && e.name === "AbortError") {
        setError("Upload paused. Choose the same file again to resume where it stopped.");
      } else {
        setError(e instanceof ApiError ? e.message : (e as Error).message || "Upload failed.");
      }
    }
  };

  return (
    <>
      <PageHeader title="Upload a video" sub="Long podcasts, interviews, lectures or streams. Large files resume if your connection drops." />
      {!user.email_verified && <div className="mb-6"><Notice tone="warn">Confirm your email address before uploading.</Notice></div>}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <div
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files[0]); }}
            onClick={() => input.current?.click()}
            onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
            role="button"
            tabIndex={0}
            aria-label="Choose a video file"
            className={`grid min-h-64 cursor-pointer place-items-center rounded-2xl border-2 border-dashed p-8 text-center transition ${
              drag ? "border-accent bg-accent/5" : "border-border hover:border-border-strong"
            }`}
          >
            <input ref={input} type="file" accept={ACCEPT} className="hidden" data-testid="file-input" onChange={(e) => pick(e.target.files?.[0])} />
            {file ? (
              <div className="space-y-2">
                <Film className="mx-auto size-8 text-accent" aria-hidden />
                <div className="font-medium">{file.name}</div>
                <div className="text-sm text-muted">{fmtBytes(file.size)}</div>
              </div>
            ) : (
              <div className="space-y-2">
                <Upload className="mx-auto size-8 text-muted" aria-hidden />
                <div className="font-medium">Drop a video here, or click to choose</div>
                <div className="text-sm text-muted">MP4, MOV, MKV, WebM, M4V or AVI, up to 4 hours</div>
              </div>
            )}
          </div>
          {progress && <div className="mt-6"><Progress value={progress.value} label={progress.note} /></div>}
          {error && <div className="mt-6"><Notice tone="danger">{error}</Notice></div>}
        </div>
        <Card className="space-y-4">
          <Field label="Project name" value={name} onChange={(e) => setName(e.target.value)} placeholder="My podcast episode" />
          <Select label="Style" value={preset} onChange={setPreset} options={PRESETS} />
          <Select label="Clips to find" value={count} onChange={setCount} options={{ "3": "3", "6": "6", "10": "10", "15": "15" }} />
          <Select label="Spoken language" value={language} onChange={setLanguage}
            options={{ "": "Detect automatically", en: "English", hi: "Hindi / Hinglish" }} />
          <p className="text-xs text-faint">Costs about 1 credit per minute to analyze, plus 1 to find clips. Credits are only charged when a step succeeds.</p>
          {progress ? (
            <Button variant="secondary" className="w-full" onClick={() => abort.current?.abort()}>Pause upload</Button>
          ) : (
            <Button className="w-full" disabled={!file || !user.email_verified} onClick={start}>Upload and find clips</Button>
          )}
        </Card>
      </div>
    </>
  );
}
