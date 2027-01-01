"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useApi } from "@/lib/hooks";
import type { ProjectOut } from "@/lib/types";
import { RequireUser, useSession } from "./session";

export function Shell({ projectId, children }: { projectId?: string; children: React.ReactNode }) {
  return (
    <RequireUser>
      <Bar projectId={projectId} />
      <main className="mx-auto max-w-[78rem] px-4 pb-20 pt-7 sm:px-6">{children}</main>
    </RequireUser>
  );
}

function Bar({ projectId }: { projectId?: string }) {
  const { user, signOut } = useSession();
  const { data: projects } = useApi<ProjectOut[]>("/projects");
  const router = useRouter();
  const pathname = usePathname();
  const tab = (href: string, label: string) => (
    <Link
      href={href}
      aria-current={pathname === href ? "page" : undefined}
      className="border-b-[3px] border-transparent pb-0.5 pt-1 font-medium hover:border-ink/40 aria-[current=page]:border-ink"
    >
      {label}
    </Link>
  );
  return (
    <header className="bg-case text-ink">
      <div className="mx-auto flex max-w-[78rem] flex-wrap items-center gap-x-7 gap-y-2 px-4 py-2.5 sm:px-6">
        <Link href="/" className="text-2xl font-bold tracking-tight">
          ReplayOps
        </Link>
        {projects && projectId && (
          <select
            aria-label="Project"
            className="rounded border border-ink bg-white px-2 py-1"
            value={projectId}
            onChange={(event) => router.push(event.target.value ? `/projects/${event.target.value}` : "/?new")}
          >
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
            <option value="">New project…</option>
          </select>
        )}
        {projectId && (
          <nav aria-label="Project" className="flex gap-5">
            {tab(`/projects/${projectId}`, "Incidents")}
            {tab(`/projects/${projectId}/events`, "Events")}
            {tab(`/projects/${projectId}/setup`, "Set up")}
          </nav>
        )}
        <button className="ml-auto underline underline-offset-3" title={user?.email} onClick={() => void signOut()}>
          Sign out
        </button>
      </div>
    </header>
  );
}

export function Problem({ message }: { message: string | undefined }) {
  return message ? (
    <p role="alert" className="error">
      {message}
    </p>
  ) : null;
}
