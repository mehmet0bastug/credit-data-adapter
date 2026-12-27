import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { formatCompact } from "./format";

export type BarRow = { name: string; value: number; detail: string[] };

/** One series, one hue. The same numbers are available as a table below the chart. */
export function BarFigure(props: { title: string; note: string; headers: string[]; rows: BarRow[]; labels?: boolean }) {
  const { title, note, headers, rows, labels = false } = props;
  return (
    <figure className="panel">
      <figcaption>
        <h2>{title}</h2>
        <p>{note}</p>
      </figcaption>
      <div className="plot" role="img" aria-label={`${title}. Değerler alttaki tabloda.`}>
        <ResponsiveContainer width="100%" height={240}>
          <BarChart data={rows} margin={{ top: 20, right: 4, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--line)" />
            <XAxis dataKey="name" tickLine={false} axisLine={{ stroke: "var(--line)" }} tick={TICK} minTickGap={8} />
            <YAxis tickLine={false} axisLine={false} tick={TICK} tickFormatter={formatCompact} width={76} />
            <Tooltip cursor={{ fill: "var(--hover)", stroke: "none" }} content={<Hint headers={headers} />} />
            <Bar dataKey="value" fill="var(--series)" maxBarSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false}>
              {labels && (
                <LabelList dataKey="value" position="top" style={TICK} formatter={(v) => formatCompact(Number(v))} />
              )}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <details>
        <summary>Tablo olarak göster</summary>
        <div className="scroll">
          <table>
            <thead>
              <tr>{headers.map((header, i) => <th key={header} className={i ? "num" : ""}>{header}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name}>
                  <td>{row.name}</td>
                  {row.detail.map((value, i) => <td key={i} className="num">{value}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

const TICK = { fill: "var(--muted)", fontSize: 13 };

function Hint(props: { headers: string[]; active?: boolean; payload?: readonly { payload?: BarRow }[] }) {
  const row = props.active ? props.payload?.[0]?.payload : undefined;
  if (!row) return null;
  return (
    <div className="hint">
      <strong>{props.headers[0]}: {row.name}</strong>
      {row.detail.map((value, i) => <span key={i}>{props.headers[i + 1]}: {value}</span>)}
    </div>
  );
}
