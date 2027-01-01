"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Problem, Shell } from "@/components/shell";
import { api } from "@/lib/api";
import { ago, dateTime, plural } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { useLive } from "@/lib/live";
import { ms, type Incident, type Overview } from "@/lib/model";

export default function ProjectPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <Shell projectId={id}>
      <Incidents id={id} />
    </Shell>
  );
}

function Incidents({ id }: { id: string }) {
  const incidents = useApi<Incident[]>(`/projects/${id}/incidents`);
  const overview = useApi<Overview>(`/projects/${id}/overview`);
  const last = useRef(0);
  useLive(`/projects/${id}/ws`, (message) => {
    // Events arrive in bursts. The lists are read again at most every two seconds.
    if (message.type !== "incident" && Date.now() - last.current < 2000) return;
    last.current = Date.now();
    void incidents.reload();
    void overview.reload();
  });
  const open = incidents.data?.filter((incident) => incident.status === "open").length;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <section>
        <h1>{open === undefined ? "Incidents" : open ? `${plural(open, "incident")} open now` : "No incident is open"}</h1>
        <div className="mt-5 grid gap-5">
          <Problem message={incidents.error ?? overview.error} />
          {incidents.data?.length === 0 && (
            <p className="panel p-5">
              Nothing has failed yet.{" "}
              <Link className="link" href={`/projects/${id}/setup`}>
                Connect a service
              </Link>{" "}
              and an incident opens here by itself when errors pile up.
            </p>
          )}
          <ul className="grid gap-2">
            {incidents.data?.map((incident) => (
              <li key={incident.id}>
                <Link
                  href={`/incidents/${incident.id}`}
                  className={`panel flex flex-wrap items-center gap-x-6 gap-y-1 border-l-[6px] px-5 py-3.5 hover:bg-white ${incident.status === "open" ? "border-fail" : "border-rule"}`}
                >
                  <span className="grow">
                    <span className="block text-lg font-semibold leading-snug">{incident.title}</span>
                    <span className="text-soft">
                      {dateTime(incident.started_at)}, lasted {ms(+new Date(incident.ended_at) - +new Date(incident.started_at))}
                      {incident.source === "manual" && ", added by hand"}
                    </span>
                  </span>
                  <span className={incident.status === "open" ? "font-semibold text-fail" : "text-soft"}>
                    {incident.status === "open" ? "✕ Open" : "Closed"}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          <ByHand id={id} />
        </div>
      </section>
      {overview.data && (
        <aside className="grid content-start gap-8">
          {overview.data.patterns.length > 0 && (
            <section>
              <h2>What keeps failing</h2>
              <ul className="mt-2 divide-y divide-rule border-y border-rule">
                {overview.data.patterns.map((pattern) => (
                  <li key={pattern.cause} className="py-2">
                    <strong className="font-semibold">{pattern.cause}</strong> caused {plural(pattern.incidents, "incident")}
                    <span className="block text-sm text-soft">Last one {ago(pattern.last_at)}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <section>
            <h2>Services</h2>
            <ul className="mt-2 divide-y divide-rule border-y border-rule">
              {overview.data.services.map((service) => (
                <li key={service.service} className="flex justify-between gap-4 py-2">
                  <span>
                    <strong className="font-semibold">{service.service}</strong>
                    <span className="block text-sm text-soft">Seen {ago(service.last_at)}</span>
                  </span>
                  <span className="text-right tabular-nums">
                    {plural(service.events, "event")}
                    <span className={`block text-sm ${service.failed ? "text-fail" : "text-soft"}`}>{service.failed} failed</span>
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      )}
    </div>
  );
}

function ByHand({ id }: { id: string }) {
  const router = useRouter();
  const [form, setForm] = useState({ title: "", from: "", to: "" });
  const { busy, error, run } = useAction();
  return (
    <details>
      <summary className="link w-fit cursor-pointer">Look at another period</summary>
      <form
        className="panel mt-3 flex flex-wrap items-end gap-4 p-5"
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () => {
            const incident = await api<Incident>(`/projects/${id}/incidents`, {
              json: { title: form.title, started_at: new Date(form.from).toISOString(), ended_at: new Date(form.to).toISOString() },
            });
            router.push(`/incidents/${incident.id}`);
          });
        }}
      >
        <label className="field grow">
          What went wrong
          <input required minLength={3} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </label>
        <label className="field">
          From
          <input required type="datetime-local" step="1" value={form.from} onChange={(e) => setForm({ ...form, from: e.target.value })} />
        </label>
        <label className="field">
          Until
          <input required type="datetime-local" step="1" value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })} />
        </label>
        <button className="button" disabled={busy}>
          Open period
        </button>
        <div className="basis-full empty:hidden">
          <Problem message={error} />
        </div>
      </form>
    </details>
  );
}
