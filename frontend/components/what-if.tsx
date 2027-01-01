"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { describe, ms, type Analysis, type Replay } from "@/lib/model";
import type { Change } from "@/lib/types";
import { Problem } from "./shell";

type Props = {
  incidentId: string;
  analysis: Analysis;
  shown: Replay | null;
  show: (replay: Replay | null) => void;
};

export function WhatIf({ incidentId, analysis, shown, show }: Props) {
  const { busy, error, run } = useAction();
  const [label, setLabel] = useState<string>();

  const replay = (name: string, changes: Change[]) =>
    run(async () => {
      let result = await api<Replay>(`/incidents/${incidentId}/replays`, { json: { changes } });
      for (let i = 0; i < 60 && ["queued", "running"].includes(result.status); i++) {
        await new Promise((resolve) => setTimeout(resolve, 300));
        result = await api<Replay>(`/replays/${result.id}`);
      }
      if (!result.result) throw new Error("The replay did not finish. Try it again.");
      setLabel(name);
      show(result);
    });

  return (
    <section className="panel p-5">
      <h2>What would have prevented it?</h2>
      <p className="max-w-[70ch] text-soft">
        A replay runs the recording again with one thing changed. Nothing real is called: no card is charged and no email
        is sent.
      </p>
      <div className="mt-4 flex flex-wrap gap-2">
        {analysis.suggestions.map((suggestion) => (
          <button
            key={suggestion.label}
            className="button quiet !whitespace-normal !text-left"
            aria-pressed={shown !== null && label === suggestion.label}
            disabled={busy}
            onClick={() => void replay(suggestion.label, suggestion.changes)}
          >
            {suggestion.label}
          </button>
        ))}
      </div>
      <Own analysis={analysis} busy={busy} replay={replay} />
      <div className="mt-4">
        <Problem message={error} />
      </div>
      {shown?.result && <Result replay={shown} back={() => show(null)} />}
    </section>
  );
}

function Result({ replay, back }: { replay: Replay; back: () => void }) {
  const { before, after, outbox, assumptions } = replay.result!;
  const fixed = before.failed - after.failed;
  const fresh = outbox.filter((item) => item.new);
  const rows: [string, string, string][] = [
    ["Requests that failed", `${before.failed} of ${before.entries}`, `${after.failed} of ${after.entries}`],
    ["Slowest 5% take longer than", ms(before.p95_ms), ms(after.p95_ms)],
  ];
  return (
    <div role="status" className="mt-5 border-t border-rule pt-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <h3 className="max-w-[40ch] text-2xl font-semibold leading-tight">
          {after.failed === 0 && before.failed > 0
            ? `If ${replay.changes.map(describe).join(" and ")}, nothing fails`
            : fixed > 0
              ? `If ${replay.changes.map(describe).join(" and ")}, ${plural(fixed, "request")} fewer fail`
              : fixed < 0
                ? `If ${replay.changes.map(describe).join(" and ")}, ${plural(-fixed, "more request")} fail`
                : `If ${replay.changes.map(describe).join(" and ")}, it fails just the same`}
        </h3>
        <div className="flex flex-wrap gap-2">
          <a className="button" href="#tape">
            See it on the tape
          </a>
          <button className="button quiet" onClick={back}>
            Back to what happened
          </button>
        </div>
      </div>
      <div className="mt-4 grid gap-8 lg:grid-cols-2">
        <table className="w-full self-start text-left tabular-nums">
          <thead className="text-soft">
            <tr>
              <th />
              <th className="pb-1 text-right font-normal">What happened</th>
              <th className="pb-1 text-right font-normal">In the replay</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([name, was, is]) => (
              <tr key={name} className="border-t border-rule">
                <td className="py-1.5">{name}</td>
                <td className="text-right">{was}</td>
                <td className="text-right font-semibold">{is}</td>
              </tr>
            ))}
            {fresh.length > 0 && (
              <tr className="border-t border-rule">
                <td className="py-1.5">Real-world effects that would be new</td>
                <td className="text-right">–</td>
                <td className="text-right font-semibold">{fresh.length}</td>
              </tr>
            )}
          </tbody>
        </table>
        <div>
          <p className="font-medium">How far to trust this</p>
          {assumptions.length === 0 && <p className="text-soft">Every step in the replay was recorded in the real run.</p>}
          <ul className="grid gap-1 text-soft">
            {assumptions.map((assumption) => (
              <li key={assumption}>{assumption}</li>
            ))}
          </ul>
          <p className="mt-2 text-sm text-soft" title={replay.digest ?? ""}>
            The same changes always give the same result. Result {replay.digest?.slice(0, 10)}
          </p>
        </div>
      </div>
    </div>
  );
}

const KINDS: [Change["type"], string][] = [
  ["fix", "works"],
  ["fail", "fails"],
  ["latency", "is slower or faster"],
  ["timeout", "gets a different timeout"],
  ["retry", "is retried"],
  ["fallback", "can be missed"],
];

function Own(props: { analysis: Analysis; busy: boolean; replay: (name: string, changes: Change[]) => Promise<boolean> }) {
  const resources = [...new Set(props.analysis.events.flatMap((event) => event.resource ?? []))].sort();
  const [form, setForm] = useState({ type: "latency" as Change["type"], resource: "", ms: "2000", factor: "3", attempts: "3", delay: "200" });
  const number = (name: "ms" | "factor" | "attempts" | "delay", label: string, step = "1") => (
    <label className="field w-36">
      {label}
      <input
        required
        type="number"
        min={name === "factor" ? "0.1" : name === "attempts" ? "1" : "0"}
        max={name === "attempts" ? "10" : undefined}
        step={step}
        value={form[name]}
        onChange={(event) => setForm({ ...form, [name]: event.target.value })}
      />
    </label>
  );
  return (
    <details className="mt-4">
      <summary className="link w-fit cursor-pointer">Try a change of your own</summary>
      <form
        className="mt-3 flex flex-wrap items-end gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          const change: Change = { type: form.type, target: { resource: form.resource } };
          if (form.type === "timeout") change.ms = Number(form.ms);
          if (form.type === "latency") change.factor = Number(form.factor);
          if (form.type === "retry") Object.assign(change, { attempts: Number(form.attempts), delay_ms: Number(form.delay) });
          void props.replay("own", [change]);
        }}
      >
        <label className="field">
          What if
          <select required value={form.resource} onChange={(event) => setForm({ ...form, resource: event.target.value })}>
            <option value="">Choose a dependency</option>
            {resources.map((resource) => (
              <option key={resource}>{resource}</option>
            ))}
          </select>
        </label>
        <label className="field">
          Change
          <select value={form.type} onChange={(event) => setForm({ ...form, type: event.target.value as Change["type"] })}>
            {KINDS.map(([type, label]) => (
              <option key={type} value={type}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {form.type === "timeout" && number("ms", "Milliseconds")}
        {form.type === "latency" && number("factor", "Times as long", "0.1")}
        {form.type === "retry" && number("attempts", "Attempts")}
        {form.type === "retry" && number("delay", "Pause in ms")}
        <button className="button" disabled={props.busy}>
          Replay
        </button>
      </form>
    </details>
  );
}
