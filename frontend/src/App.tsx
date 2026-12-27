import { type FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, type LoanType, request, scoped, type Session, type SyncList } from "./api";
import { Choice, Failure } from "./components";
import { LOAN_TYPES } from "./labels";
import { Data } from "./pages/Data";
import { Mappings } from "./pages/Mappings";
import { Overview } from "./pages/Overview";
import { Profile } from "./pages/Profile";
import { Upload } from "./pages/Upload";
import { Validation } from "./pages/Validation";

const TABS = {
  genel: "Genel bakış",
  yukle: "Yükle ve senkronize et",
  veri: "Veri",
  dogrulama: "Doğrulama",
  profil: "Profil",
  ai: "AI eşlemeleri",
};
type Tab = keyof typeof TABS;
const STORAGE = "session"; // sessionStorage: gone when the browser tab is closed

export function App() {
  const [session, setSession] = useState<Session | null>(() => JSON.parse(sessionStorage.getItem(STORAGE) ?? "null"));
  function change(next: Session | null) {
    if (next) sessionStorage.setItem(STORAGE, JSON.stringify(next));
    else sessionStorage.removeItem(STORAGE);
    setSession(next);
  }
  return session ? <Workspace session={session} logout={() => change(null)} /> : <Login login={change} />;
}

function Login({ login }: { login: (session: Session) => void }) {
  const [key, setKey] = useState("");
  const [error, setError] = useState<ApiError | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      const { tenant_id } = await request<{ tenant_id: string }>(key.trim(), "/api/me");
      login({ key: key.trim(), tenant: tenant_id });
    } catch (problem) {
      setError(problem instanceof ApiError ? problem : new ApiError(0, "NETWORK"));
    }
  }
  return (
    <main className="login">
      <h1>Kredi portföyü</h1>
      <p>Bankanızın API key'i ile giriş yapın. Hangi bankanın verisini göreceğinizi key belirler.</p>
      <form onSubmit={submit}>
        <label className="field">
          API key
          <input type="password" autoComplete="off" required value={key} onChange={(event) => setKey(event.target.value)} />
        </label>
        <button className="primary">Giriş yap</button>
      </form>
      {error && <Failure error={error} />}
    </main>
  );
}

function Workspace({ session, logout }: { session: Session; logout: () => void }) {
  const [loanType, setLoanType] = useState<LoanType>("RETAIL");
  const [tab, setTab] = useTab();
  const [report, setReport] = useState<string | null>(null);
  const scope = { ...session, loanType };
  const { syncs, error, refresh } = useSyncs(scope, logout);

  // The latest run that says something about the data: was the newest version accepted?
  const verdict = syncs?.syncs.find((run) => ["succeeded", "no_change", "rejected"].includes(run.status));
  const rejected = verdict?.status === "rejected" ? verdict : null;

  function open(next: Tab, syncId: string | null = null) {
    setReport(syncId);
    setTab(next);
  }

  return (
    <>
      <header>
        <h1>{session.tenant}</h1>
        <Choice
          label="Kredi tipi"
          options={LOAN_TYPES}
          value={loanType}
          onChange={(value) => {
            setReport(null);
            setLoanType(value);
          }}
        />
        <button className="link" onClick={logout}>Çıkış</button>
      </header>
      <nav aria-label="Sayfalar">
        {(Object.keys(TABS) as Tab[]).map((name) => (
          <button key={name} aria-current={name === tab ? "page" : undefined} onClick={() => open(name)}>{TABS[name]}</button>
        ))}
      </nav>
      <main>
        {rejected && syncs && (
          <div className="alert bad" role="alert">
            <span>
              ✕ v{rejected.bank_version} reddedildi,{" "}
              {syncs.active ? `v${syncs.active.version} gösteriliyor.` : "gösterilecek geçerli bir sürüm yok."}
            </span>
            {tab !== "dogrulama" && <button onClick={() => open("dogrulama")}>Hataları gör</button>}
          </div>
        )}
        {error && <Failure error={error} retry={refresh} />}
        {!syncs && !error && <p className="note" role="status">Yükleniyor…</p>}
        {syncs && (
          // A new key per loan type resets page state such as cursors and selected codes.
          <div key={loanType}>
            {tab === "genel" && <Overview scope={scope} syncs={syncs} />}
            {tab === "yukle" && (
              <Upload scope={scope} syncs={syncs} refresh={refresh} showReport={(id) => open("dogrulama", id)} />
            )}
            {tab === "veri" && <Data scope={scope} />}
            {tab === "dogrulama" && (
              <Validation scope={scope} syncs={syncs} syncId={report} showLatest={() => setReport(null)} />
            )}
            {tab === "profil" && <Profile scope={scope} syncs={syncs} />}
            {tab === "ai" && <Mappings scope={scope} syncs={syncs} />}
          </div>
        )}
      </main>
    </>
  );
}

function useTab(): [Tab, (tab: Tab) => void] {
  const read = () => (location.hash.slice(1) in TABS ? (location.hash.slice(1) as Tab) : "genel");
  const [tab, setTab] = useState<Tab>(read);
  useEffect(() => {
    const update = () => setTab(read());
    addEventListener("hashchange", update);
    return () => removeEventListener("hashchange", update);
  }, []);
  return [tab, (next) => (location.hash = next)];
}

/** Polls the sync history: every second while a job runs, otherwise every five. */
function useSyncs(scope: Session & { loanType: LoanType }, logout: () => void) {
  const path = scoped(scope, "/api/sync");
  const [state, setState] = useState<{ path: string; syncs: SyncList | null; error: ApiError | null }>();
  const [round, setRound] = useState(0);
  const refresh = useCallback(() => setRound((n) => n + 1), []);
  useEffect(() => {
    const abort = new AbortController();
    let timer = 0;
    async function load() {
      let delay = 5000;
      try {
        const syncs = await request<SyncList>(scope.key, path, { signal: abort.signal });
        if (syncs.syncs.some((run) => run.finished_at === null)) delay = 1000;
        setState({ path, syncs, error: null });
      } catch (problem) {
        if (abort.signal.aborted) return;
        const error = problem instanceof ApiError ? problem : new ApiError(0, "NETWORK");
        if (error.status === 401) return logout();
        setState((old) => ({ path, syncs: old?.path === path ? old.syncs : null, error }));
      }
      if (!abort.signal.aborted) timer = window.setTimeout(load, delay);
    }
    load();
    return () => {
      abort.abort();
      clearTimeout(timer);
    };
  }, [scope.key, path, round]);
  const current = state?.path === path ? state : null;
  return { syncs: current?.syncs ?? null, error: current?.error ?? null, refresh };
}
