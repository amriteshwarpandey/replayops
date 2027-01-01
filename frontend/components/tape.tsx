"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { clock, ms, type ReplayEvent, type TapeEvent } from "@/lib/model";

const ROW = 24;
const GUTTER = 104;
const HEAD = 0.38; // the read head stands still at this share of the width
const COLORS: Record<string, string> = { ok: "#2f6fa8", error: "#c22f12" };

export type Mark = TapeEvent & { changed?: boolean; inferred?: boolean; note?: string | null };

/** Recorded events, or the same events as a replay moved and changed them. */
export function marksOf(events: TapeEvent[], replay?: ReplayEvent[]): Mark[] {
  if (!replay) return events;
  const changed = new Map(replay.map((event) => [event.id, event]));
  return events.flatMap((event) => {
    const now = changed.get(event.id);
    if (!now) return [];
    const at = { start: now.start ?? event.start, duration: now.duration ?? event.duration };
    return [{ ...event, ...at, status: now.status, changed: now.changed, inferred: now.inferred, note: now.note }];
  });
}

/** Give every event a row inside its service, below its parent and clear of its neighbours. */
function layout(marks: Mark[]) {
  const sorted = [...marks].sort((a, b) => a.start - b.start || b.duration - a.duration);
  const lanes = new Map<string, number[]>(); // service -> end time of each row
  const rows = new Map<string, number>();
  const service = new Map(marks.map((mark) => [mark.id, mark.service]));
  for (const mark of sorted) {
    const ends = lanes.get(mark.service) ?? [];
    lanes.set(mark.service, ends);
    const inside = mark.parent && service.get(mark.parent) === mark.service ? rows.get(mark.parent)! + 1 : 0;
    let row = inside;
    while ((ends[row] ?? -Infinity) > mark.start + 0.01) row++;
    ends[row] = mark.start + Math.max(mark.duration, 1);
    rows.set(mark.id, row);
  }
  let y = 0;
  const offsets = [...lanes].map(([name, ends]) => {
    const lane = { name, y, height: ends.length * ROW + 14 };
    y += lane.height;
    return lane;
  });
  return { rows, lanes: offsets, height: y };
}

type Props = {
  marks: Mark[];
  origin: string;
  at: number;
  setAt: (at: number) => void;
  end: number;
  chosen: string | null;
  choose: (id: string | null) => void;
  caption: string;
};

export function Tape({ marks, origin, at, setAt, end, chosen, choose, caption }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [span, setSpan] = useState(3000);
  const [playing, setPlaying] = useState(false);
  const drag = useRef<{ x: number; at: number; moved: boolean } | null>(null);
  const now = useRef(at);
  useEffect(() => {
    now.current = at;
  }, [at]);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(entry!.contentRect.width));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    let before = performance.now();
    const step = (time: number) => {
      const next = Math.min(end, now.current + (time - before) * (span / 6000));
      before = time;
      now.current = next;
      setAt(next);
      if (next >= end) setPlaying(false);
      else frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, span, end, setAt]);

  const { rows, lanes, height } = useMemo(() => layout(marks), [marks]);
  const laneY = useMemo(() => new Map(lanes.map((lane) => [lane.name, lane.y])), [lanes]);
  const byId = useMemo(() => new Map(marks.map((mark) => [mark.id, mark])), [marks]);
  const trace = chosen ? byId.get(chosen)?.trace_id : undefined;
  // A job runs in a trace of its own, so follow parents and children too.
  const family = useMemo(() => {
    if (!trace) return null;
    const ids = new Set(marks.filter((m) => m.trace_id === trace).map((m) => m.id));
    for (const mark of marks) if (mark.parent && ids.has(mark.parent)) ids.add(mark.id);
    for (const mark of marks) if (mark.parent && ids.has(mark.parent)) ids.add(mark.id);
    return ids;
  }, [marks, trace]);

  const plot = Math.max(1, width - GUTTER);
  const scale = plot / span;
  const head = GUTTER + plot * HEAD;
  const x = (t: number) => head + (t - at) * scale;
  const from = at - span * HEAD;
  const to = from + span;
  const visible = marks.filter((mark) => mark.start + mark.duration >= from - 50 && mark.start <= to);
  const middle = (mark: Mark) => laneY.get(mark.service)! + 7 + rows.get(mark.id)! * ROW + ROW / 2;
  const grid = [50, 100, 250, 500, 1000, 2000, 5000, 10_000].find((step) => step * scale > 95) ?? 20_000;

  return (
    <div id="tape" className="panel scroll-mt-4 overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-rule px-4 py-3">
        <button className="button w-24" onClick={() => setPlaying(!playing && at < end)}>
          {playing ? "Pause" : "Play"}
        </button>
        <p className="min-w-36 text-xl font-semibold tabular-nums">{clock(origin, at)}</p>
        <p className="grow text-soft">{caption}</p>
        <label className="flex items-center gap-2">
          Show
          <select className="pick" value={span} onChange={(event) => setSpan(Number(event.target.value))}>
            <option value={1000}>1 second</option>
            <option value={3000}>3 seconds</option>
            <option value={10000}>10 seconds</option>
            <option value={30000}>30 seconds</option>
          </select>
        </label>
      </div>
      <div
        ref={box}
        className="tape relative select-none"
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          setPlaying(false);
          drag.current = { x: event.clientX, at, moved: false };
        }}
        onPointerMove={(event) => {
          const start = drag.current;
          if (!start) return;
          const dx = event.clientX - start.x;
          if (!start.moved && Math.abs(dx) < 4) return;
          if (!start.moved) event.currentTarget.setPointerCapture(event.pointerId);
          start.moved = true;
          setAt(Math.min(end, Math.max(0, start.at - dx / scale)));
        }}
        onPointerUp={() => {
          if (drag.current && !drag.current.moved) choose(null);
          drag.current = null;
        }}
        onPointerCancel={() => (drag.current = null)}
      >
        <svg width={width} height={height + 26} role="group" aria-label="Recorded events by service" className="block">
          <clipPath id="tape-plot">
            <rect x={GUTTER} y="0" width={plot} height={height + 26} />
          </clipPath>
          {lanes.map((lane, i) => (
            <rect key={lane.name} y={lane.y} width={width} height={lane.height} fill={i % 2 ? "#e9edef" : "#f4f6f7"} />
          ))}
          <g clipPath="url(#tape-plot)">
            {Array.from({ length: Math.ceil(span / grid) + 1 }, (_, i) => (Math.floor(from / grid) + i) * grid)
              .filter((t) => t >= 0)
              .map((t) => (
                <g key={t}>
                  <line x1={x(t)} x2={x(t)} y1="0" y2={height} stroke="#1b232817" />
                  <text x={x(t) + 4} y={height + 18} fontSize="13" fill="#4e5b63">
                    {clock(origin, t).slice(3, grid < 1000 ? 12 : 8)}
                  </text>
                </g>
              ))}
            {/* Who called whom, for the selected request. */}
            {family &&
              visible.map((mark) => {
                const parent = mark.parent && family.has(mark.id) ? byId.get(mark.parent) : undefined;
                if (!parent || parent.service === mark.service) return null;
                return (
                  <path
                    key={mark.id}
                    d={`M${x(Math.min(parent.start + parent.duration, mark.start))} ${middle(parent) + 8}L${x(mark.start)} ${middle(mark) - 8}`}
                    stroke="#1b2328"
                    strokeWidth="1.5"
                    fill="none"
                  />
                );
              })}
            {visible.map((mark) => {
              const w = Math.max(mark.duration * scale, 4);
              const left = Math.max(x(mark.start), GUTTER);
              const shown = x(mark.start) + w - left;
              const skipped = mark.status !== "ok" && mark.status !== "error";
              const text = `${mark.status === "error" ? "✕ " : ""}${mark.name}`;
              return (
                <g
                  key={mark.id}
                  role="button"
                  tabIndex={0}
                  aria-label={`${mark.service}, ${mark.name}, ${mark.error && mark.status === "error" ? mark.error : mark.status}, ${ms(mark.duration)}`}
                  aria-pressed={mark.id === chosen}
                  className="cursor-pointer outline-offset-0"
                  opacity={family && !family.has(mark.id) ? 0.22 : 1}
                  onPointerUp={(event) => {
                    if (drag.current?.moved) return;
                    event.stopPropagation();
                    drag.current = null;
                    choose(mark.id);
                  }}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      choose(mark.id);
                    }
                  }}
                >
                  <title>{`${mark.name}, ${ms(mark.duration)}${mark.error && mark.status === "error" ? `, ${mark.error}` : ""}`}</title>
                  <rect
                    x={x(mark.start)}
                    y={middle(mark) - 9}
                    width={w}
                    height={18}
                    rx={Math.min(3, w / 2)}
                    fill={skipped ? "#f4f6f7" : (COLORS[mark.status] ?? COLORS.ok)}
                    stroke={mark.id === chosen ? "#1b2328" : skipped ? "#4e5b63" : "none"}
                    strokeWidth={mark.id === chosen ? 3 : 1}
                    strokeDasharray={skipped ? "3 3" : undefined}
                  />
                  {shown > text.length * 7.2 + 12 && (
                    <text x={left + 6} y={middle(mark) + 4.5} fontSize="13" fill={skipped ? "#1b2328" : "#fff"}>
                      {text}
                    </text>
                  )}
                </g>
              );
            })}
            <line x1={head} x2={head} y1="0" y2={height} stroke="#1b2328" strokeWidth="2" />
            <path d={`M${head - 8} 0h16l-8 10z`} fill="#f4590e" stroke="#1b2328" strokeWidth="1.5" />
          </g>
          {lanes.map((lane) => (
            <g key={lane.name}>
              <rect y={lane.y} width={GUTTER} height={lane.height} fill="#d3dade" />
              <text x="12" y={lane.y + 24} fontSize="15" fontWeight="600" fill="#1b2328">
                {lane.name}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <Whole marks={marks} at={at} setAt={setAt} end={end} origin={origin} stop={() => setPlaying(false)} />
      <ul className="flex flex-wrap gap-x-6 gap-y-1 border-t border-rule px-4 py-2 text-soft" aria-label="Legend">
        <li className="flex items-center gap-2">
          <span className="h-3 w-5 rounded-sm bg-ok" /> Worked
        </li>
        <li className="flex items-center gap-2">
          <span className="h-3 w-5 rounded-sm bg-fail" /> ✕ Failed
        </li>
        {marks.some((m) => m.status === "skipped") && (
          <li className="flex items-center gap-2">
            <span className="h-3 w-5 rounded-sm border border-dashed border-soft" /> Did not happen
          </li>
        )}
        <li>Drag the tape, or select an event to follow its request.</li>
      </ul>
    </div>
  );
}

/** The whole recording: how much happened, and how much of it failed. */
function Whole(props: Pick<Props, "marks" | "at" | "setAt" | "end" | "origin"> & { stop: () => void }) {
  const { marks, at, setAt, end, origin, stop } = props;
  const bins = useMemo(() => {
    const count = 160;
    const result = Array.from({ length: count }, () => ({ ok: 0, failed: 0 }));
    for (const mark of marks) {
      const bin = result[Math.min(count - 1, Math.floor((mark.start / end) * count))];
      if (bin) bin[mark.status === "error" ? "failed" : "ok"]++;
    }
    return result;
  }, [marks, end]);
  const most = Math.max(1, ...bins.map((bin) => bin.ok + bin.failed));
  return (
    <div className="relative h-16 border-t border-rule bg-white">
      <svg viewBox="0 0 160 40" preserveAspectRatio="none" className="absolute inset-0 h-full w-full" aria-hidden="true">
        {bins.map((bin, i) => {
          const [ok, failed] = [(bin.ok / most) * 34, (bin.failed / most) * 34];
          return (
            <g key={i}>
              <rect x={i} y={40 - failed} width="0.8" height={failed} fill="#c22f12" />
              <rect x={i} y={40 - failed - ok} width="0.8" height={ok} fill="#2f6fa8" />
            </g>
          );
        })}
      </svg>
      <input
        type="range"
        className="scrub absolute inset-0"
        min={0}
        max={end}
        step={50}
        value={at}
        aria-label="Position on the recording"
        aria-valuetext={clock(origin, at)}
        onChange={(event) => {
          stop();
          setAt(Number(event.target.value));
        }}
      />
    </div>
  );
}
