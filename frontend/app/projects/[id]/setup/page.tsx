"use client";

import { useParams } from "next/navigation";
import { useState } from "react";
import { Problem, Shell } from "@/components/shell";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { KeyCreated, KeyOut, ProjectOut } from "@/lib/types";

export default function SetupPage() {
  const { id } = useParams<{ id: string }>();
  const { data: projects } = useApi<ProjectOut[]>("/projects");
  const owner = projects?.find((project) => project.id === id)?.role === "owner";
  return (
    <Shell projectId={id}>
      <h1>Set up</h1>
      <div className="mt-6 grid grid-cols-[minmax(0,1fr)] items-start gap-6 lg:grid-cols-2">
        <section className="panel grid gap-3 p-5">
          <h2>Connect a Python service</h2>
          <p>Install the recorder and add it to a FastAPI or Starlette app. It sends events in the background.</p>
          <pre className="overflow-x-auto rounded bg-ink p-4 text-sm leading-relaxed text-white">{`from replayops_sdk import Recorder, ReplayOpsMiddleware

recorder = Recorder("${process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}",
                    key="rpl_...", service="orders")
app.add_middleware(ReplayOpsMiddleware, recorder=recorder)

with recorder.span("call", "payments.charge",
                   resource="payments-api"):
    ...`}</pre>
          <p className="text-soft">
            Other languages can send OpenTelemetry traces as JSON to <code>/api/v1/ingest/otlp/v1/traces</code> with the same
            key. Passwords, tokens, card numbers and email addresses are removed before anything is stored.
          </p>
        </section>
        <div className="grid gap-6">
          <Keys id={id} owner={owner} />
          {owner && <People id={id} />}
        </div>
      </div>
    </Shell>
  );
}

function Keys({ id, owner }: { id: string; owner: boolean }) {
  const keys = useApi<KeyOut[]>(owner ? `/projects/${id}/keys` : null);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<KeyCreated>();
  const { busy, error, run } = useAction();
  if (!owner) return <p className="panel p-5">Only an owner of the project can manage its keys.</p>;
  return (
    <section className="panel p-5">
      <h2>Keys</h2>
      <p className="text-soft">A service uses a key to send events. It cannot read anything.</p>
      <Problem message={keys.error ?? error} />
      {fresh && (
        <div role="status" className="mt-3 border-l-4 border-good bg-white p-3">
          <p>Copy this key now. It is not shown again.</p>
          <code className="select-all break-all">{fresh.key}</code>
        </div>
      )}
      <ul className="mt-3 divide-y divide-rule">
        {keys.data
          ?.filter((key) => !key.revoked_at)
          .map((key) => (
            <li key={key.id} className="flex flex-wrap justify-between gap-x-4 py-2">
              <span>
                {key.name} <span className="text-soft">ends in {key.hint}, made {ago(key.created_at)}</span>
              </span>
              <button
                className="link text-fail"
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    await api(`/projects/${id}/keys/${key.id}`, { method: "DELETE" });
                    await keys.reload();
                  })
                }
              >
                Revoke
              </button>
            </li>
          ))}
      </ul>
      <form
        className="mt-3 flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () => {
            setFresh(await api<KeyCreated>(`/projects/${id}/keys`, { json: { name } }));
            setName("");
            await keys.reload();
          });
        }}
      >
        <label className="field grow">
          Key name
          <input required placeholder="orders service" value={name} onChange={(event) => setName(event.target.value)} />
        </label>
        <button className="button" disabled={busy}>
          Create key
        </button>
      </form>
    </section>
  );
}

function People({ id }: { id: string }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const [done, setDone] = useState<string>();
  const { busy, error, run } = useAction();
  return (
    <section className="panel p-5">
      <h2>Add a colleague</h2>
      <p className="text-soft">They need an account first.</p>
      <form
        className="mt-3 flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          setDone(undefined);
          void run(async () => {
            await api(`/projects/${id}/members`, { method: "PUT", json: { email, role } });
            setDone(`${email} can now open this project.`);
            setEmail("");
          });
        }}
      >
        <label className="field min-w-48 grow">
          Email
          <input required type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
        </label>
        <label className="field">
          Role
          <select value={role} onChange={(event) => setRole(event.target.value)}>
            <option value="member">Member</option>
            <option value="owner">Owner</option>
          </select>
        </label>
        <button className="button" disabled={busy}>
          Add colleague
        </button>
      </form>
      <div className="mt-3">
        <Problem message={error} />
        {done && <p role="status">✓ {done}</p>}
      </div>
    </section>
  );
}
