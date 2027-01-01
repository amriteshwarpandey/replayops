"use client";

import { useParams } from "next/navigation";
import { useRef, useState } from "react";
import { Problem, Shell } from "@/components/shell";
import { dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { useLive } from "@/lib/live";
import { ms, type Overview } from "@/lib/model";
import type { EventOut } from "@/lib/types";

export default function EventsPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <Shell projectId={id}>
      <h1>Events</h1>
      <Events id={id} />
    </Shell>
  );
}

function Events({ id }: { id: string }) {
  const [filter, setFilter] = useState({ text: "", service: "", status: "", trace_id: "" });
  const [typed, setTyped] = useState("");
  const { data: overview } = useApi<Overview>(`/projects/${id}/overview`);
  const query = new URLSearchParams(Object.entries(filter).filter(([, value]) => value));
  const events = useApi<EventOut[]>(`/projects/${id}/events?limit=100&${query}`, { keep: true });
  const last = useRef(0);
  const connected = useLive(`/projects/${id}/ws`, () => {
    if (Date.now() - last.current < 1500) return;
    last.current = Date.now();
    void events.reload();
  });
  return (
    <div className="mt-5 grid grid-cols-[minmax(0,1fr)] gap-4">
      <form
        className="flex flex-wrap items-end gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          setFilter({ ...filter, text: typed });
        }}
      >
        <label className="field min-w-56 grow">
          Name or error contains
          <input value={typed} onChange={(event) => setTyped(event.target.value)} />
        </label>
        <label className="field">
          Service
          <select value={filter.service} onChange={(event) => setFilter({ ...filter, service: event.target.value })}>
            <option value="">All</option>
            {overview?.services.map((s) => (
              <option key={s.service}>{s.service}</option>
            ))}
          </select>
        </label>
        <label className="field">
          Result
          <select value={filter.status} onChange={(event) => setFilter({ ...filter, status: event.target.value })}>
            <option value="">All</option>
            <option value="ok">Worked</option>
            <option value="error">Failed</option>
          </select>
        </label>
        <button className="button">Search</button>
      </form>
      <p className="text-soft">
        {filter.trace_id ? (
          <button className="link" onClick={() => setFilter({ ...filter, trace_id: "" })}>
            Stop showing only this request
          </button>
        ) : connected ? (
          "The newest 100 events. New ones appear by themselves."
        ) : (
          "The newest 100 events."
        )}
      </p>
      <Problem message={events.error} />
      <div className="panel overflow-x-auto">
        <table className="w-full min-w-[46rem] text-left">
          <thead className="text-soft">
            <tr className="border-b border-rule">
              {["Time", "Service", "Event", "Took", ""].map((title, i) => (
                <th key={i} className="px-4 py-2 font-normal">
                  {title}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {events.data?.map((event) => (
              <tr key={event.id} className="border-b border-rule align-top last:border-0">
                <td className="whitespace-nowrap px-4 py-2">{dateTime(event.ts)}</td>
                <td className="px-4 py-2">{event.service}</td>
                <td className="px-4 py-2">
                  {event.name}
                  {event.error && <span className="block text-fail">✕ {event.error}</span>}
                </td>
                <td className="whitespace-nowrap px-4 py-2">{ms(event.duration_ms)}</td>
                <td className="whitespace-nowrap px-4 py-2 text-right">
                  <button className="link" onClick={() => setFilter({ text: "", service: "", status: "", trace_id: event.trace_id })}>
                    Whole request
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {events.data?.length === 0 && <p className="p-5">No event matches. Remove a filter.</p>}
      </div>
    </div>
  );
}
