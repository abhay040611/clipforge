import { ArrowRight, AudioLines, Captions, Crop, Quote, ShieldCheck, Sparkles } from "lucide-react";
import Link from "next/link";
import { ThemeToggle } from "@/components/theme-toggle";
import { Logo } from "@/components/logo";
import { Hero } from "./hero";

const FEATURES = [
  {
    icon: Sparkles,
    title: "Moments, not loud bits",
    body: "Reads the whole conversation, finds complete thoughts with a real hook and payoff, and skips intros, sponsor reads and outros.",
  },
  {
    icon: Quote,
    title: "No invented quotes",
    body: "Every hook marked as a quote is checked word for word against the transcript. Rewrites are labelled as editor text.",
  },
  {
    icon: Crop,
    title: "Framing that follows the speaker",
    body: "Face tracking with zero-lag smoothing for 9:16, 1:1, 16:9 and 4:5. Falls back to a blurred fill instead of cutting off heads.",
  },
  {
    icon: Captions,
    title: "Captions in your language",
    body: "Word-synced captions in five styles, with Devanagari Hindi and Hinglish in Latin script.",
  },
  {
    icon: AudioLines,
    title: "Clean, consistent audio",
    body: "Voice cleanup, loudness matched to platform targets, and your own music ducked under speech.",
  },
  {
    icon: ShieldCheck,
    title: "You stay in control",
    body: "Every clip is an editable document with version history. AI does the first cut; you get the final say.",
  },
];

const SCORES = [
  ["Hook", 8.2], ["Curiosity", 7.4], ["Context", 9.1], ["Ending", 7.8],
] as const;

export default function Landing() {
  return (
    <div className="grid-glow min-h-screen">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex items-center gap-2 text-sm">
          <ThemeToggle className="mr-1" />
          <Link href="/login" className="rounded-lg px-3 py-2 text-muted hover:text-text">Sign in</Link>
          <Link href="/signup" className="rounded-lg bg-text px-3 py-2 font-medium text-bg hover:opacity-90">Start free</Link>
        </nav>
      </header>

      <main className="mx-auto max-w-6xl px-6">
        <Hero />

        <section className="mt-20 grid gap-4 md:grid-cols-3" aria-label="Features">
          {FEATURES.map(({ icon: Icon, title, body }) => (
            <div key={title} className="rounded-xl border border-border bg-surface/70 p-5 backdrop-blur">
              <Icon className="size-5 text-accent" aria-hidden />
              <h3 className="mt-3 font-medium">{title}</h3>
              <p className="mt-1.5 text-sm leading-relaxed text-muted">{body}</p>
            </div>
          ))}
        </section>

        <section className="mt-20 grid items-center gap-10 rounded-2xl border border-border bg-surface/70 p-8 md:grid-cols-2">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">Every score shows its reasons</h2>
            <p className="mt-3 text-sm leading-relaxed text-muted">
              Ten dimensions, from hook strength to ending, each with a one-line reason and the sentences behind it.
              They are editorial estimates to help you choose, never a promise of views.
            </p>
            <Link href="/signup" className="mt-6 inline-flex items-center gap-2 text-sm text-accent hover:underline">
              Try it on your own video <ArrowRight className="size-4" aria-hidden />
            </Link>
          </div>
          <div className="space-y-3 rounded-xl border border-border bg-bg p-5" aria-label="Example score breakdown">
            <div className="flex items-baseline justify-between">
              <span className="text-sm text-muted">Example clip · Podcast Viral</span>
              <span className="text-2xl font-semibold tabular-nums">8.1</span>
            </div>
            {SCORES.map(([label, v]) => (
              <div key={label}>
                <div className="flex justify-between text-xs"><span className="text-muted">{label}</span><span>{v}</span></div>
                <div className="mt-1 h-1.5 rounded-full bg-surface-2"><div className="h-full rounded-full bg-accent/80" style={{ width: `${v * 10}%` }} /></div>
              </div>
            ))}
            <p className="text-xs text-faint">“Opens with a strong claim (nobody, biggest); ends on a conclusive line.”</p>
          </div>
        </section>
      </main>

      <footer className="mx-auto mt-24 max-w-6xl border-t border-border px-6 py-8 text-xs text-faint">
        ClipForge AI · Use only videos you have the rights to.
      </footer>
    </div>
  );
}
