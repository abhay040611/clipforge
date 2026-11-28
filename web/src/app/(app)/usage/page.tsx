"use client";
import { useEffect, useState } from "react";
import { PageHeader } from "@/components/shell";
import { Card, Empty, Select, Spinner, Stat } from "@/components/ui";
import { api } from "@/lib/api";

type Point = { day: string; value: number };
type Usage = {
  days: number; credits_used: Point[]; minutes_analysed: Point[]; exports: Point[];
  totals: { credits_used: number; minutes_analysed: number; exports: number };
};

function Bars({ title, points, days, unit }: { title: string; points: Point[]; days: number; unit: string }) {
  // one bar per calendar day, so quiet days show as gaps instead of disappearing
  const byDay = new Map(points.map((p) => [p.day, p.value]));
  const today = new Date();
  const series = Array.from({ length: days }, (_, i) => {
    const d = new Date(today); d.setDate(today.getDate() - (days - 1 - i));
    const key = d.toISOString().slice(0, 10);
    return { key, value: byDay.get(key) ?? 0 };
  });
  const max = Math.max(1, ...series.map((s) => s.value));
  return (
    <Card>
      <h2 className="mb-3 text-sm font-medium">{title}</h2>
      <div className="flex h-28 items-end gap-px" role="img" aria-label={`${title}, last ${days} days`}>
        {series.map((s) => (
          <div key={s.key} title={`${s.key}: ${s.value} ${unit}`} className="flex-1 rounded-t-sm bg-accent/80"
            style={{ height: `${s.value ? Math.max(4, (s.value / max) * 100) : 0}%` }} />
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-faint"><span>{series[0].key}</span><span>today</span></div>
    </Card>
  );
}

export default function UsagePage() {
  const [days, setDays] = useState("30");
  const [u, setU] = useState<Usage | null>(null);
  useEffect(() => { api<Usage>(`/usage?days=${days}`).then(setU).catch(() => {}); }, [days]);

  return (
    <>
      <PageHeader title="Usage" sub="Credits, minutes analysed and exports, from your account's records." />
      <div className="mb-6 max-w-[10rem]">
        <Select label="Period" value={days} onChange={setDays} options={{ "7": "7 days", "30": "30 days", "90": "90 days" }} />
      </div>
      {!u ? <Spinner /> : (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <Stat label="Credits used" value={u.totals.credits_used} sub="1 credit per started minute of video analysed" />
            <Stat label="Minutes analysed" value={u.totals.minutes_analysed} />
            <Stat label="Clips exported" value={u.totals.exports} />
          </div>
          {u.totals.credits_used + u.totals.exports === 0 ? <div className="mt-8"><Empty title="No usage in this period" /></div> : (
            <div className="mt-8 grid gap-4 lg:grid-cols-3">
              <Bars title="Credits used" points={u.credits_used} days={u.days} unit="credits" />
              <Bars title="Minutes analysed" points={u.minutes_analysed} days={u.days} unit="min" />
              <Bars title="Exports" points={u.exports} days={u.days} unit="exports" />
            </div>
          )}
        </>
      )}
    </>
  );
}
