import type { Point } from "./api";

const SPAN = { "24h": 86400e3, "7d": 7 * 86400e3, "30d": 30 * 86400e3 } as Record<string, number>;

function smooth(pts: [number, number][]): string {
  if (pts.length < 2) return pts.length ? `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}` : "";
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i];
    const mx = (x0 + x1) / 2;
    d += ` C${mx.toFixed(1)},${y0.toFixed(1)} ${mx.toFixed(1)},${y1.toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
  }
  return d;
}

function label(t: number, range: string) {
  const d = new Date(t);
  return range === "24h"
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { month: "short", day: "numeric" });
}

/** Response time as one accent line on a muted grid, with an up/down strip underneath. */
export default function Chart({ points, range }: { points: Point[]; range: string }) {
  if (points.length === 0) return <div className="chart-empty">No checks in this range yet. The first results appear within a minute or two.</div>;
  const W = 800, H = 300, L = 44, R = 12, T = 24, STRIP = 16, GAP = 14, AX = 20;
  const bucket = range === "24h" ? 300e3 : 3600e3;
  const ts = points.map(p => new Date(p.t).getTime());
  const t1 = Math.max(...ts) + bucket;
  const dom = Math.max(Math.min(SPAN[range], t1 - Math.min(...ts)), bucket * 12);
  const t0 = t1 - dom;
  const plotH = H - T - STRIP - GAP - AX;
  const x = (t: number) => L + ((t - t0) / dom) * (W - L - R);
  const lat = points.filter(p => p.avg_ms != null);
  const maxRaw = Math.max(50, ...lat.map(p => p.avg_ms as number));
  const step = maxRaw > 1000 ? 500 : maxRaw > 400 ? 200 : maxRaw > 150 ? 100 : 50;
  const maxL = Math.ceil(maxRaw / step) * step;
  const y = (v: number) => T + plotH - (v / maxL) * plotH;
  const slot = Math.max(2, (bucket / dom) * (W - L - R) - 1);
  const line = smooth(lat.map(p => [x(new Date(p.t).getTime()) + slot / 2, y(p.avg_ms as number)]));
  const ticks = [0, maxL / 2, maxL];
  const stripY = T + plotH + GAP;
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Response time over the last ${range}, peak ${maxRaw} milliseconds`}>
        {ticks.map(v => (
          <g key={v}>
            <line className="grid" x1={L} x2={W - R} y1={y(v)} y2={y(v)} />
            <text className="axis" x={L - 8} y={y(v) + 4} textAnchor="end">{v}</text>
          </g>
        ))}
        <text className="axis unit" x={L - 8} y={8} textAnchor="end">ms</text>
        <path className="line" d={line} />
        {lat.length <= 48 && lat.map((p, i) => (
          <circle key={i} className="dot" r="2.5" cx={x(new Date(p.t).getTime()) + slot / 2} cy={y(p.avg_ms as number)} />
        ))}
        {points.map((p, i) => (
          <rect key={i} x={x(new Date(p.t).getTime())} y={stripY} width={slot} height={STRIP} rx="1.5"
                className={p.up_pct >= 99.9 ? "ok" : p.up_pct > 0 ? "part" : "bad"}>
            <title>{new Date(p.t).toLocaleString()}: {p.up_pct}% up{p.avg_ms != null ? `, ${p.avg_ms} ms` : ""}</title>
          </rect>
        ))}
        <text className="axis" x={L} y={H - 2}>{label(t0, range)}</text>
        <text className="axis" x={W - R} y={H - 2} textAnchor="end">{label(t1, range)}</text>
      </svg>
      <figcaption>
        <span className="key"><i className="k-line" />Average response</span>
        <span className="key"><i className="k-ok" />Up</span>
        <span className="key"><i className="k-part" />Partly down</span>
        <span className="key"><i className="k-bad" />Down</span>
      </figcaption>
    </figure>
  );
}
