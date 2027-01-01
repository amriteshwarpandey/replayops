import type { Metadata } from "next";
import { SignIn } from "@/components/sign-in";

export const metadata: Metadata = { title: "Sign in" };

// One checkout on the tape: the call to payments gives up, and the failure climbs back to the customer.
const LANES: [string, [number, number, boolean][]][] = [
  ["gateway", [[2, 17, true], [24, 16, true], [45, 52, false]]],
  ["orders", [[4, 15, true], [26, 14, true], [48, 46, false]]],
  ["payments", [[6, 10, true], [29, 9, true], [51, 40, false]]],
  ["worker", [[18, 9, true], [39, 5, true]]],
];

export default function LoginPage() {
  return (
    <main className="min-h-dvh">
      <div className="bg-case px-5 pb-14 pt-6 sm:px-10">
        <div className="mx-auto max-w-5xl">
          <p className="text-2xl font-bold tracking-tight">ReplayOps</p>
          <h1 className="mt-10 max-w-[17ch] !text-5xl sm:!text-6xl">Play the outage back until you find the cause</h1>
        </div>
      </div>
      <div className="px-5 sm:px-10">
        <div className="mx-auto grid max-w-5xl gap-10 md:grid-cols-[1.35fr_1fr]">
        <div>
          <div className="relative -mt-6 overflow-hidden rounded border-2 border-ink bg-panel" aria-hidden="true">
            {LANES.map(([name, marks], i) => (
              <div key={name} className={`flex items-center ${i % 2 ? "bg-[#e9edef]" : ""}`}>
                <span className="w-24 bg-[#d3dade] px-3 py-3 font-semibold">{name}</span>
                <span className="relative h-12 grow">
                  {marks.map(([left, width, ok]) => (
                    <span
                      key={left}
                      className={`absolute top-4 h-5 rounded-sm ${ok ? "bg-ok" : "bg-fail"}`}
                      style={{ left: `${left}%`, width: `${width}%` }}
                    />
                  ))}
                </span>
              </div>
            ))}
            <span className="absolute inset-y-0 left-[62%] w-0.5 bg-ink" />
          </div>
          <p className="mt-6 max-w-[52ch] pb-10 text-lg text-soft">
            ReplayOps records what your services did, lines it up on one clock, and names the failure that set off the
            others. Then it runs the recording again with a fix, without touching anything real.
          </p>
        </div>
        <div className="pb-12 pt-8">
          <SignIn demo={[{ email: "demo@example.com", label: "Open the demo shop" }]} />
        </div>
        </div>
      </div>
    </main>
  );
}
