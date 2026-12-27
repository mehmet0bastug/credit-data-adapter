import type { Mapping, Scope, SyncList } from "../api";
import { Async } from "../components";
import { formatCell, formatMoment } from "../format";
import { columnLabel } from "../labels";
import { useApi } from "../useApi";

export function Mappings({ scope, syncs }: { scope: Scope; syncs: SyncList }) {
  const path = `/api/mappings?${new URLSearchParams({ tenant_id: scope.tenant })}`;
  const state = useApi<{ mappings: Mapping[] }>(scope.key, path, syncs.syncs[0]?.finished_at);
  return (
    <>
      <p className="note">
        Kuralların tanımadığı kategori değerleri isteğe bağlı bir dil modeline sorulur. Modele yalnızca alan adı, izinli kodlar ve
        değerin kendisi gider. Liste bankanın iki kredi tipini de kapsar.
      </p>
      <Async
        state={state}
        empty={(data) => data.mappings.length === 0}
        emptyText="Henüz modele sorulmuş bir değer yok. Model kapalıysa tanınmayan değerler doğrulama hatası olur."
      >
        {(data) => (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Alan</th>
                  <th>Kaynak değer</th>
                  <th>Atanan kod</th>
                  <th>Model</th>
                  <th>Zaman</th>
                </tr>
              </thead>
              <tbody>
                {data.mappings.map((item) => (
                  <tr key={`${item.field}/${item.raw_value}/${item.created_at}`}>
                    <td title={item.field}>{columnLabel(item.field)}</td>
                    <td><code>{item.raw_value}</code></td>
                    <td>
                      {item.code === "UNKNOWN" ? "Eşlenemedi" : formatCell(item.field, item.code)} <code>{item.code}</code>
                    </td>
                    <td>{item.model}</td>
                    <td>{formatMoment(item.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Async>
    </>
  );
}
