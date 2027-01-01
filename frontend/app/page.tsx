"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Problem, Shell } from "@/components/shell";
import { api } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { ProjectOut } from "@/lib/types";

export default function Home() {
  return (
    <Shell>
      <Start />
    </Shell>
  );
}

function Start() {
  const { data: projects, error } = useApi<ProjectOut[]>("/projects");
  const router = useRouter();
  const [name, setName] = useState("");
  const action = useAction();
  const adding = typeof window !== "undefined" && new URLSearchParams(window.location.search).has("new");
  const first = projects?.[0];
  useEffect(() => {
    if (first && !adding) router.replace(`/projects/${first.id}`);
  }, [first, adding, router]);

  if (error) return <Problem message={error} />;
  if (!projects || (first && !adding)) return null;
  return (
    <form
      className="panel grid max-w-lg gap-4 p-6"
      onSubmit={(event) => {
        event.preventDefault();
        void action.run(async () => {
          const project = await api<ProjectOut>("/projects", { json: { name } });
          router.push(`/projects/${project.id}/setup`);
        });
      }}
    >
      <h1>Create a project</h1>
      <p className="text-soft">A project holds the events of services that work together, usually one per environment.</p>
      <label className="field">
        Project name
        <input required placeholder="Shop production" value={name} onChange={(event) => setName(event.target.value)} />
      </label>
      <Problem message={action.error} />
      <button className="button justify-self-start" disabled={action.busy}>
        Create project
      </button>
    </form>
  );
}
