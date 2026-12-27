import { useState } from "react";
import { type Dataset, type Profile as Statistics, type Scope, scoped, type SyncList } from "../api";
import { Async, DatasetChoice } from "../components";
import { formatCell, formatCount, formatPercent } from "../format";
import { columnLabel, ROLES } from "../labels";
import { useApi } from "../useApi";

export function Profile({ scope, syncs }: { scope: Scope; syncs: SyncList }) {
  const [dataset, setDataset] = useState<Dataset>("credits");
  const state = useApi<Statistics>(scope.key, scoped(scope, "/api/profiling", { dataset }), syncs.active?.version);
  return (
    <>
      <DatasetChoice value={dataset} onChange={setDataset} />
      <Async state={state} empty={(data) => data.columns.length === 0} emptyText="Bu kredi tipi için henüz yüklenmiş veri yok.">
        {(data) => (
          <>
            <p className="note">
              {formatCount(data.row_count)} satır, {data.columns.length} alan, sürüm v{data.snapshot_version}
            </p>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Alan</th>
                    <th>Tür</th>
                    <th>Boş oranı</th>
                    <th className="num">En küçük</th>
                    <th className="num">En büyük</th>
                    <th className="num">Ortalama</th>
                    <th className="num">Standart sapma</th>
                    <th className="num">Farklı değer</th>
                    <th>En sık değer</th>
                  </tr>
                </thead>
                <tbody>
                  {data.columns.map((column) => {
                    const show = (value: string | null) => formatCell(column.column_name, value);
                    return (
                      <tr key={column.column_name}>
                        <td title={column.column_name}>{columnLabel(column.column_name)}</td>
                        <td>{ROLES[column.role]}</td>
                        <td>
                          <span className="meter">
                            <i style={{ width: `${column.null_ratio * 100}%` }} />
                          </span>
                          {formatPercent(column.null_ratio)}
                        </td>
                        <td className="num">{show(column.min_value)}</td>
                        <td className="num">{show(column.max_value)}</td>
                        <td className="num">{show(column.avg_value)}</td>
                        <td className="num">{show(column.stddev_value)}</td>
                        <td className="num">{column.distinct_count === null ? "–" : formatCount(column.distinct_count)}</td>
                        <td>
                          {show(column.top_value)}
                          {column.top_count !== null && <small> ({formatCount(column.top_count)} kez)</small>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Async>
    </>
  );
}
