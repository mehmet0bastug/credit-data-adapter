import { useEffect, useState } from "react";
import { type DataPage, type Dataset, type Scope, scoped } from "../api";
import { Async, DatasetChoice } from "../components";
import { formatCell, formatCount, isNumeric } from "../format";
import { columnLabel } from "../labels";
import { useApi } from "../useApi";

const PAGE_SIZE = 50;

export function Data({ scope }: { scope: Scope }) {
  const [dataset, setDataset] = useState<Dataset>("credits");
  return (
    <>
      <DatasetChoice value={dataset} onChange={setDataset} />
      <Pages key={dataset} scope={scope} dataset={dataset} />
    </>
  );
}

function Pages({ scope, dataset }: { scope: Scope; dataset: Dataset }) {
  // Cursors of the pages visited so far; the last one is on screen.
  const [cursors, setCursors] = useState<string[]>([""]);
  const [restarted, setRestarted] = useState(false);
  const cursor = cursors.at(-1) ?? "";
  const params = { dataset, limit: String(PAGE_SIZE), ...(cursor && { cursor }) };
  const state = useApi<DataPage>(scope.key, scoped(scope, "/api/data", params));
  const changed = state.error?.code === "DATA_CHANGED";
  useEffect(() => {
    if (!changed) return;
    setCursors([""]);
    setRestarted(true);
  }, [changed]);

  const first = (cursors.length - 1) * PAGE_SIZE + 1;
  return (
    <>
      {restarted && <div className="alert warn" role="status">! Bu sırada yeni bir sürüm yüklendi. İlk sayfaya dönüldü.</div>}
      <Async state={state} empty={(data) => data.total_rows === 0} emptyText="Bu kredi tipi için henüz yüklenmiş veri yok.">
        {(data) => (
          <>
            <div className="pager">
              <span>
                {formatCount(first)}–{formatCount(first + data.rows.length - 1)} / {formatCount(data.total_rows)} satır, sürüm v
                {data.snapshot_version}
              </span>
              <button disabled={cursors.length === 1} onClick={() => setCursors(cursors.slice(0, -1))}>Önceki</button>
              <button
                disabled={data.next_cursor === null}
                onClick={() => {
                  setRestarted(false);
                  setCursors([...cursors, data.next_cursor!]);
                }}
              >
                Sonraki
              </button>
            </div>
            <div className="scroll tall">
              <table>
                <thead>
                  <tr>
                    {data.columns.map((name) => (
                      <th key={name} title={name} className={isNumeric(name) ? "num" : ""}>{columnLabel(name)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => (
                    <tr key={`${row.loan_account_number}/${row.installment_number ?? ""}`}>
                      {data.columns.map((name) => (
                        <td key={name} className={isNumeric(name) ? "num" : ""}>{formatCell(name, row[name] ?? null)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Async>
    </>
  );
}
