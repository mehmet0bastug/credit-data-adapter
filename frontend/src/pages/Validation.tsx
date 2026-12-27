import { useState } from "react";
import { type IssueCount, type Scope, scoped, type Severity, type SyncList, type Validation as Report } from "../api";
import { Async, Status } from "../components";
import { formatCount, formatMoment } from "../format";
import { columnLabel, DATASETS, ISSUES } from "../labels";
import { useApi } from "../useApi";

type Props = { scope: Scope; syncs: SyncList; syncId: string | null; showLatest: () => void };
const GROUPS: { severity: Severity; title: string; none: string }[] = [
  { severity: "ERROR", title: "✕ Hatalar", none: "Hata yok." },
  { severity: "WARNING", title: "! Uyarılar", none: "Uyarı yok." },
];

export function Validation({ scope, syncs, syncId, showLatest }: Props) {
  const params: Record<string, string> = syncId ? { sync_id: syncId, limit: "1" } : { limit: "1" };
  const latest = syncs.syncs.find((run) => run.finished_at !== null)?.sync_id;
  const state = useApi<Report>(scope.key, scoped(scope, "/api/validation", params), latest);
  return (
    <Async state={state} empty={(data) => data.sync === null} emptyText="Henüz doğrulanmış bir sürüm yok.">
      {(data) => {
        const run = data.sync!;
        return (
          <>
            <div className="report">
              <h2>Sürüm v{run.bank_version}</h2>
              <Status status={run.status} />
              <span className="note">{formatMoment(run.queued_at)}</span>
              {syncId && <button className="link" onClick={showLatest}>Son rapora dön</button>}
            </div>
            <p className="note">
              {run.status === "rejected"
                ? "Tek bir hata bile sürümün tamamını durdurur; önceki veri değişmeden kalır."
                : "Uyarılar yüklemeyi engellemez; kaynaktaki tutarsızlıkları gösterir."}
            </p>
            <Codes key={run.sync_id} scope={scope} syncId={run.sync_id} counts={data.counts} />
          </>
        );
      }}
    </Async>
  );
}

function Codes({ scope, syncId, counts }: { scope: Scope; syncId: string; counts: IssueCount[] }) {
  const [selected, setSelected] = useState<IssueCount | null>(counts[0] ?? null);
  return (
    <div className="split issues">
      <div>
        {GROUPS.map(({ severity, title, none }) => {
          const group = counts.filter((count) => count.severity === severity);
          return (
            <section key={severity} className="panel">
              <h2>{title}</h2>
              {group.length === 0 && <p className="note">{none}</p>}
              <ul className="codes">
                {group.map((count) => (
                  <li key={count.dataset + count.code}>
                    <button aria-pressed={count === selected} onClick={() => setSelected(count)}>
                      <span>
                        {ISSUES[count.code] ?? count.code}
                        <small>{DATASETS[count.dataset]}, {count.code}</small>
                      </span>
                      <b>{formatCount(count.total)}</b>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
      {selected && <Details key={selected.dataset + selected.code} scope={scope} syncId={syncId} count={selected} />}
    </div>
  );
}

function Details({ scope, syncId, count }: { scope: Scope; syncId: string; count: IssueCount }) {
  const { code, dataset, total } = count;
  const params = { sync_id: syncId, code, dataset, limit: "1000" };
  const state = useApi<Report>(scope.key, scoped(scope, "/api/validation", params));
  return (
    <section className="panel">
      <h2>{ISSUES[code] ?? code}</h2>
      <Async state={state} empty={(data) => data.issues.length === 0} emptyText="Bu kod için örnek satır saklanmadı.">
        {({ issues }) => (
          <>
            <p className="note">
              {issues.length < total
                ? `${formatCount(total)} kayıttan ilk ${formatCount(issues.length)} örnek.`
                : `${formatCount(total)} kayıt.`}
            </p>
            <div className="scroll tall">
              <table>
                <thead>
                  <tr>
                    <th className="num">Satır</th>
                    <th>Kolon</th>
                    <th>Ham değer</th>
                    <th>Açıklama</th>
                  </tr>
                </thead>
                <tbody>
                  {issues.map((issue, i) => (
                    <tr key={i}>
                      <td className="num">{issue.line === null ? "–" : formatCount(issue.line)}</td>
                      <td title={issue.column_name ?? ""}>{issue.column_name ? columnLabel(issue.column_name) : "–"}</td>
                      <td>{issue.raw_value === null ? "–" : <code>{issue.raw_value || "(boş)"}</code>}</td>
                      <td className="wrap">{issue.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Async>
    </section>
  );
}
