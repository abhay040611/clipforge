"use client";
import { ArrowRight, Play } from "lucide-react";
import { motion } from "motion/react";
import Link from "next/link";

const STEPS = ["Upload a long video", "AI finds the moments", "Get finished clips"];

export function Hero() {
  return (
    <section className="pt-16 text-center md:pt-24">
      <motion.div initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.5 }}>
        <span className="inline-flex items-center gap-2 rounded-full border border-border bg-surface/80 px-3 py-1 text-xs text-muted">
          <span className="size-1.5 rounded-full bg-accent" /> Podcasts · interviews · lectures · streams
        </span>
        <h1 className="mx-auto mt-6 max-w-3xl text-4xl font-semibold leading-tight tracking-tight md:text-6xl">
          Long videos in. <span className="accent-text">Clips worth watching</span> out.
        </h1>
        <p className="mx-auto mt-5 max-w-xl text-base leading-relaxed text-muted">
          ClipForge AI understands what was said, picks complete moments with a real hook, and edits them with
          captions, framing and clean audio. Then you fine-tune anything you like.
        </p>
        <div className="mt-8 flex flex-wrap justify-center gap-3">
          <Link href="/signup" className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-accent-strong to-accent-2-strong px-5 py-2.5 text-sm font-semibold text-on-accent shadow-[0_0_32px_-8px_var(--accent)] hover:brightness-110">
            Start free <ArrowRight className="size-4" aria-hidden />
          </Link>
          <Link href="/login" className="inline-flex items-center gap-2 rounded-lg border border-border bg-surface px-5 py-2.5 text-sm hover:border-border-strong">
            <Play className="size-4" aria-hidden /> Sign in
          </Link>
        </div>
      </motion.div>
      <ol className="mx-auto mt-14 grid max-w-3xl gap-3 sm:grid-cols-3">
        {STEPS.map((s, i) => (
          <motion.li
            key={s}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.25 + i * 0.12 }}
            className="rounded-xl border border-border bg-surface/70 px-4 py-3 text-left text-sm"
          >
            <span className="text-xs text-accent">0{i + 1}</span>
            <div className="mt-0.5">{s}</div>
          </motion.li>
        ))}
      </ol>
    </section>
  );
}
