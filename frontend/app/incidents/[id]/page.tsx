"use client";

import { useParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Problem, Shell } from "@/components/shell";
import { marksOf, Tape } from "@/components/tape";
import { WhatIf } from "@/components/what-if";
import { api } from "@/lib/api";
import { dateTime, plural } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { clock, describe, ms, type Analysis, type Cause, type Incident, type Replay, type State, type TapeEvent } from "@/lib/model";

export default function IncidentPage() {
  const { id } = useParams<{ id: string }>();
  const incident = useApi<Incident>(`/incidents/${id}`);
  const analysis = useApi<Analysis>(`/incidents/${id}/analysis`);
  return (
    <Shell projectId={incident.data?.project_id}>
      <Problem message={incident.error ?? analysis.error} />
      {incident.data && analysis.data && (
        <Body incident={incident.data} analysis={analysis.data} reload={incident.reload} />
      )}
      {!incident.error && !analysis.error && !analysis.data && <p className="text-soft">Rewinding the recording…</p>}
    </Shell>
  );
}

function Body({ incident, analysis, reload }: { incident: Incident; analysis: Analysis; reload: () => Promise<void> }) {
  const main = analysis.causes[0];
  const events = analysis.events;
  const [at, setAt] = useState(main?.first_at ?? 0);
  const [chosen, setChosen] = useState<string | null>(main?.chain[0] ?? null);
  const [replay, setReplay] = useState<Replay | null>(null);
  const byId = useMemo(() => new Map(events.map((event) => [event.id, event])), [events]);
  const marks = useMemo(() => marksOf(events, replay?.result?.events), [events, replay]);
  const end = useMemo(() => Math.max(1, ...events.map((e) => e.start + e.duration)), [events]);
  const go = (event: TapeEvent | undefined) => {
    if (!event) return;
    setChosen(event.id);
    setAt(event.start);
  };

  if (!events.length) return <p className="panel p-6">No events were recorded in this period.</p>;
  const mark = marks.find((m) => m.id === chosen);
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>{main ? `${main.subject} caused ${main.explains} of ${plural(main.failures, "failure")}` : incident.title}</h1>
          <p className="mt-1.5 text-soft">
            {dateTime(incident.started_at)}, for {ms(+new Date(incident.ended_at) - +new Date(incident.started_at))}.{" "}
            {plural(events.length, "event")} recorded.
            {Object.entries(analysis.clock_offsets).map(
              ([service, offset]) => ` The clock of ${service} was ${ms(Math.abs(offset))} ${offset > 0 ? "ahead" : "behind"}, which is corrected here.`,
            )}
            {analysis.truncated && " The recording is long, so only its first part is shown."}
          </p>
        </div>
        <a className="button quiet" href={`/api/v1/incidents/${incident.id}/report.md`} download={`incident-${incident.id.slice(0, 8)}.md`}>
          Download report
        </a>
      </header>

      <Tape
        marks={marks}
        origin={analysis.origin}
        at={at}
        setAt={setAt}
        end={end}
        chosen={chosen}
        choose={setChosen}
        caption={replay ? `Replay: if ${replay.changes.map(describe).join(" and ")}` : "What happened"}
      />

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <section className="panel p-5">
          <h2>{mark ? mark.name : "Selected event"}</h2>
          {!mark && <p className="text-soft">Select an event on the tape.</p>}
          {mark && (
            <dl className="mt-2 grid grid-cols-[7.5rem_1fr] gap-y-1.5">
              <dt className="text-soft">Service</dt>
              <dd>{mark.service}</dd>
              {mark.resource && (
                <>
                  <dt className="text-soft">Talks to</dt>
                  <dd>{mark.resource}</dd>
                </>
              )}
              <dt className="text-soft">Time</dt>
              <dd className="tabular-nums">
                {clock(analysis.origin, mark.start)}, took {ms(mark.duration)}
              </dd>
              <dt className="text-soft">Result</dt>
              <dd className={mark.status === "error" ? "font-medium text-fail" : ""}>
                {mark.status === "ok" ? "Worked" : mark.status === "error" ? `✕ ${mark.error ?? "Failed"}` : "Did not happen"}
              </dd>
              {mark.note && (
                <>
                  <dt className="text-soft">In the replay</dt>
                  <dd>
                    {mark.note}
                    {mark.inferred && " (worked out, not recorded)"}
                  </dd>
                </>
              )}
              {mark.side_effect && (
                <>
                  <dt className="text-soft">Effect</dt>
                  <dd>It changed something in the real world.</dd>
                </>
              )}
            </dl>
          )}
        </section>
        <Moment incident={incident.id} at={at} />
      </div>

      {analysis.causes.length > 0 && (
        <section className="panel p-5">
          <h2>How it spread</h2>
          {analysis.causes.slice(0, 3).map((cause, i) => (
            <Chain key={cause.subject} cause={cause} first={i === 0} byId={byId} go={go} />
          ))}
        </section>
      )}

      {analysis.stranded_effects.length > 0 && (
        <section className="panel border-l-[6px] border-fail p-5">
          <h2>
            {analysis.stranded_effects.length} times the work was done but the request failed
          </h2>
          <p className="max-w-[75ch]">
            The customer saw an error, yet {[...new Set(analysis.stranded_effects.map((e) => e.name))].join(" and ")} went
            through. Check these for refunds or repeats before you close the incident.
          </p>
          <ul className="mt-3 flex flex-wrap gap-2">
            {analysis.stranded_effects.map((effect) => (
              <li key={effect.id}>
                <button className="button quiet tabular-nums" onClick={() => go(byId.get(effect.id))}>
                  {clock(analysis.origin, effect.at).slice(0, 8)}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <WhatIf incidentId={incident.id} analysis={analysis} shown={replay} show={setReplay} />
      <Notes incident={incident} reload={reload} />
    </div>
  );
}

function Chain({ cause, first, byId, go }: { cause: Cause; first: boolean; byId: Map<string, TapeEvent>; go: (event: TapeEvent | undefined) => void }) {
  return (
    <div className="mt-3">
      {!first && (
        <p className="border-t border-rule pt-3">
          <strong>{cause.subject}</strong> also explains {cause.explains} of {cause.failures} failures.
        </p>
      )}
      <ol className="grid gap-x-3 gap-y-2 md:flex md:items-stretch">
        {cause.chain.map((id, i) => {
          const event = byId.get(id);
          return (
            event && (
              <li key={id} className="flex items-center gap-3 md:flex-1">
                {i > 0 && <span aria-hidden="true" className="h-0 w-0 border-y-8 border-l-12 border-y-transparent border-l-fail max-md:hidden" />}
                <button className="h-full w-full rounded bg-white px-3 py-2 text-left hover:outline-2 hover:outline-ink" onClick={() => go(event)}>
                  <span className="block text-sm text-soft">{event.service}</span>
                  <span className="block font-medium leading-snug">{event.name}</span>
                  <span className="block text-sm leading-snug text-fail">{event.error}</span>
                </button>
              </li>
            )
          );
        })}
      </ol>
    </div>
  );
}

/** What every service was doing at the read head. Waits until the tape rests. */
function Moment({ incident, at }: { incident: string; at: number }) {
  const [still, setStill] = useState(at);
  useEffect(() => {
    const timer = setTimeout(() => setStill(at), 180);
    return () => clearTimeout(timer);
  }, [at]);
  const { data, error } = useApi<State>(`/incidents/${incident}/state?at=${Math.round(still)}`, { keep: true });
  const down = Object.entries(data?.resources ?? {}).filter(([, state]) => state !== "ok");
  return (
    <section className="panel p-5">
      <h2>At this moment, as recorded</h2>
      <Problem message={error} />
      <ul className="mt-2 grid gap-2">
        {Object.entries(data?.services ?? {}).map(([name, service]) => (
          <li key={name} className="grid gap-x-4 sm:grid-cols-[6.5rem_1fr]">
            <strong className="font-semibold">{name}</strong>
            <span>
              {service.running.length ? `Working on ${[...new Set(service.running)].join(", ")}` : "Idle"}
              <span className="block text-sm text-soft">
                {service.finished} done, {service.failed} failed
                {service.last_error && `. Last error: ${service.last_error}`}
              </span>
            </span>
          </li>
        ))}
      </ul>
      {data && (
        <p className={`mt-3 border-t border-rule pt-3 ${down.length ? "font-medium text-fail" : "text-soft"}`}>
          {down.length ? `✕ Last call failed: ${down.map(([name]) => name).join(", ")}` : "The last call to every dependency worked."}
        </p>
      )}
    </section>
  );
}

function Notes({ incident, reload }: { incident: Incident; reload: () => Promise<void> }) {
  const [notes, setNotes] = useState(incident.notes);
  const { busy, error, run } = useAction();
  const save = (json: object) =>
    run(async () => {
      await api(`/incidents/${incident.id}`, { method: "PATCH", json });
      await reload();
    });
  return (
    <section className="panel grid gap-3 p-5">
      <label className="field">
        <span className="text-xl font-semibold">What we learned</span>
        <textarea rows={4} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Cause, fix, and who follows up" />
        <span className="hint">It becomes part of the report.</span>
      </label>
      <Problem message={error} />
      <div className="flex flex-wrap gap-2">
        <button className="button" disabled={busy || notes === incident.notes} onClick={() => void save({ notes })}>
          {notes === incident.notes ? "Saved" : "Save notes"}
        </button>
        <button className="button quiet" disabled={busy} onClick={() => void save({ status: incident.status === "open" ? "closed" : "open" })}>
          {incident.status === "open" ? "Close the incident" : "Reopen the incident"}
        </button>
      </div>
    </section>
  );
}
