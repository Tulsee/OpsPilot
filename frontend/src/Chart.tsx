import { useId, useState } from "react";
import { quantity, utcTime } from "./format";

export interface Series {
  name: string;
  slot: 1 | 2 | 3;
  points: { t: number; v: number | null }[];
}

/** Split at missing values. A gap in the data stays a gap in the line. */
export function segments(values: (number | null)[]): { i: number; v: number }[][] {
  const out: { i: number; v: number }[][] = [];
  let run: { i: number; v: number }[] = [];
  values.forEach((v, i) => {
    if (v === null) {
      if (run.length) out.push(run);
      run = [];
    } else run.push({ i, v });
  });
  if (run.length) out.push(run);
  return out;
}

const W = 520, H = 170, L = 58, R = 10, TOP = 10, B = 24;

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return ([1, 2, 2.5, 5, 10].find((m) => m * p >= v) ?? 10) * p;
}

export function Chart({ title, unit, series, band }: { title: string; unit: string; series: Series[]; band?: [number, number] }) {
  const [at, setAt] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const id = useId();
  const times = [...new Set(series.flatMap((s) => s.points.map((p) => p.t)))].sort((a, b) => a - b);
  const known = series.flatMap((s) => s.points.flatMap((p) => (p.v === null ? [] : [p.v])));
  const t0 = times[0] ?? 0, t1 = times[times.length - 1] ?? 1;
  const max = niceMax(Math.max(...known, unit === "ratio" ? 0.05 : 0));
  const x = (t: number) => L + ((t - t0) / Math.max(1, t1 - t0)) * (W - L - R);
  const y = (v: number) => H - B - (v / max) * (H - TOP - B);
  const value = (s: Series, t: number) => s.points.find((p) => p.t === t)?.v ?? null;
  const active = at === null ? undefined : times[at];

  return (
    <figure className="chart">
      <figcaption>
        <h3 id={id}>{title}</h3>
        <button type="button" className="link" aria-pressed={table} onClick={() => setTable(!table)}>
          {table ? "Show chart" : "Show table"}
        </button>
      </figcaption>
      {!known.length ? (
        <p className="empty">No measurements in this interval. Service health is unknown, not healthy.</p>
      ) : table ? (
        <div className="scroll" tabIndex={0} role="region" aria-labelledby={id}>
          <table>
            <thead><tr><th>Time (UTC)</th>{series.map((s) => <th key={s.name} className="num">{s.name}</th>)}</tr></thead>
            <tbody>
              {times.map((t) => (
                <tr key={t}><td>{utcTime(t)}</td>{series.map((s) => <td key={s.name} className="num">{quantity(value(s, t), unit)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="plot">
          <svg
            viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby={id} tabIndex={0}
            onMouseMove={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              const t = t0 + (((e.clientX - r.left) / r.width) * W - L) / (W - L - R) * (t1 - t0);
              setAt(times.reduce((best, v, i) => (Math.abs(v - t) < Math.abs((times[best] ?? 0) - t) ? i : best), 0));
            }}
            onMouseLeave={() => setAt(null)}
            onBlur={() => setAt(null)}
            onKeyDown={(e) => {
              const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
              if (d) { e.preventDefault(); setAt(Math.min(times.length - 1, Math.max(0, (at ?? (d > 0 ? -1 : times.length)) + d))); }
            }}
          >
            {band && (
              <rect className="band" x={Math.max(L, x(band[0]))} y={TOP} height={H - TOP - B}
                width={Math.max(2, Math.min(W - R, x(band[1])) - Math.max(L, x(band[0])))} />
            )}
            {[0, 0.5, 1].map((f) => (
              <g key={f}>
                <line className="grid" x1={L} x2={W - R} y1={y(max * f)} y2={y(max * f)} />
                <text x={L - 6} y={y(max * f) + 4} textAnchor="end">{quantity(max * f, unit)}</text>
              </g>
            ))}
            {[0, 0.5, 1].map((f) => (
              <text key={f} x={L + f * (W - L - R)} y={H - 6} textAnchor={f === 0 ? "start" : f === 1 ? "end" : "middle"}>
                {utcTime(t0 + f * (t1 - t0))}
              </text>
            ))}
            {series.map((s) =>
              segments(s.points.map((p) => p.v)).map((run) => {
                const xy = run.map((p) => [x(s.points[p.i]!.t), y(p.v)] as const);
                return run.length === 1 ? (
                  <circle key={`${s.name}${run[0]!.i}`} className={`dot s${s.slot}`} cx={xy[0]![0]} cy={xy[0]![1]} r={2.5} />
                ) : (
                  <polyline key={`${s.name}${run[0]!.i}`} className={`line s${s.slot}`} points={xy.map((p) => p.join(",")).join(" ")} />
                );
              }),
            )}
            {active !== undefined && (
              <g>
                <line className="cross" x1={x(active)} x2={x(active)} y1={TOP} y2={H - B} />
                {series.map((s) => {
                  const v = value(s, active);
                  return v === null ? null : <circle key={s.name} className={`dot ring s${s.slot}`} cx={x(active)} cy={y(v)} r={4} />;
                })}
              </g>
            )}
          </svg>
          {active !== undefined && (
            <div className="tip" role="status" style={{ left: `${(x(active) / W) * 100}%` }} data-side={x(active) > W / 2 ? "left" : "right"}>
              <strong>{utcTime(active)} UTC</strong>
              {series.map((s) => (
                <span key={s.name}><i className={`key s${s.slot}`} />{s.name} {quantity(value(s, active), unit)}</span>
              ))}
            </div>
          )}
        </div>
      )}
    </figure>
  );
}

export function Legend({ series, band }: { series: { name: string; slot: number }[]; band?: string }) {
  return (
    <p className="legend">
      {series.map((s) => <span key={s.name}><i className={`key s${s.slot}`} />{s.name}</span>)}
      {band && <span><i className="key bandkey" />{band}</span>}
    </p>
  );
}
