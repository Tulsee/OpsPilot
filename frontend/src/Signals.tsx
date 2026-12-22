import { useQueries } from "@tanstack/react-query";
import { api, type Metrics, type Services } from "./api";
import { Chart, Legend, type Series } from "./Chart";
import { SIGNALS } from "./format";
import { Problem, useApi } from "./ui";

const slot = (i: number) => (Math.min(i, 2) + 1) as 1 | 2 | 3;

export function Signals({ runId, services, start, end, band, bandLabel }: { runId: string; services: string[]; start: string; end: string; band?: [number, number]; bandLabel?: string }) {
  // Color follows the service, so it stays the same on every page and filter.
  const names = [...services].sort().slice(0, 3);
  const overview = useApi<Services>("/services");
  const SHOWN = overview.data?.signals ?? [];
  const jobs = SHOWN.flatMap((signal) => names.map((service) => ({ signal, service })));
  const results = useQueries({
    queries: jobs.map(({ signal, service }) => {
      const q = new URLSearchParams({ signal, start, end, run_id: runId });
      const path = `/services/${service}/metrics?${q}`;
      return { queryKey: [path], queryFn: () => api<Metrics>(path), staleTime: 30_000 };
    }),
  });
  const failed = results.find((r) => r.error);
  if (failed) return <Problem error={failed.error} />;
  if (!overview.data || results.some((r) => !r.data)) return <p className="soft" role="status">Loading measurements</p>;
  return (
    <>
      <Legend series={names.map((name, i) => ({ name, slot: slot(i) }))} band={bandLabel} />
      <div className="charts">
        {SHOWN.map((signal) => {
          const mine = names.map((_, i) => results[jobs.findIndex((j) => j.signal === signal) + i]!.data!);
          const series: Series[] = mine.map((d, i) => ({
            name: names[i]!, slot: slot(i), points: d.points.map((p) => ({ t: Date.parse(p.start), v: p.value })),
          }));
          return <Chart key={signal} title={SIGNALS[signal]!} unit={mine[0]?.unit ?? ""} series={series} band={band} />;
        })}
      </div>
    </>
  );
}
