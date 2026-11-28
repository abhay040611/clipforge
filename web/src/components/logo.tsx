import Link from "next/link";

// Original ClipForge AI mark: a frame being cut by a spark.
export function Logo({ href = "/" }: { href?: string }) {
  return (
    <Link href={href} className="flex items-center gap-2 font-semibold tracking-tight" aria-label="ClipForge AI home">
      <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden>
        <defs>
          <linearGradient id="cf" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="var(--accent)" />
            <stop offset="1" stopColor="var(--accent-2)" />
          </linearGradient>
        </defs>
        <rect x="3" y="7" width="18" height="18" rx="4" fill="none" stroke="url(#cf)" strokeWidth="2.5" />
        <path d="M18 4 L29 15 L22 15 L27 28 L14 13 L21 13 Z" fill="url(#cf)" />
      </svg>
      <span>
        ClipForge <span className="accent-text">AI</span>
      </span>
    </Link>
  );
}
