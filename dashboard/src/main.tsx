import { StrictMode, useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

type RunSummary = {id: string; report: string; status: string; mode: string; created_at: string};
type Task = {id: string; status: string; attempts: number};
type RunEvent = {seq: number; kind: string; at: string; data: Record<string, unknown>};
type Artifact = {name: string; hash: string};
type Check = {status: string; seconds: number; failed_cases?: string[]; output?: string};
type Verification = {diff?: string; checks?: Record<string, Check>; regressions?: string[]; policy_failure?: string};
type Detail = {
  id: string; status: string; checkpoint_id?: string; started_at?: string; finished_at?: string;
  cancel_requested: boolean; artifacts: Artifact[]; tasks: Task[]; input_tokens: number; output_tokens: number;
  request: {report: string; repository: string; mode: string; tokens: number};
  budget_used: number;
  result?: {reason?: string; diagnosis?: string; rationale?: string; repairs?: number;
    evidence?: Record<string, unknown>; verification?: Verification};
};

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

const actions = {"X-PatchPilot-Action": "1"};
const readable = (value: string) => value.replaceAll("_", " ");
const stamp = (value: string) => new Date(value).toLocaleTimeString([], {hour12: false});
const terminal = new Set(["pass", "fail", "inconclusive", "cancelled"]);

function Status({value}: {value: string}) {
  return <span className={`status status-${value}`}>{readable(value)}</span>;
}

function Submission({onRun}: {onRun: (id: string) => void}) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<{body: string; key: string} | null>(null);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSending(true);
    setError("");
    try {
      const form = new FormData(event.currentTarget);
      const repository = String(form.get("repository")).trim();
      const reproduction = String(form.get("reproduction")).trim();
      const fixture = form.get("benchmark") ? repository : null;
      const argv: unknown = reproduction ? JSON.parse(reproduction) : null;
      if (argv !== null && (!Array.isArray(argv) || argv.some(arg => typeof arg !== "string"))) {
        throw new Error("Reproduction must be a JSON array of command arguments.");
      }
      const body = JSON.stringify({repository, report: String(form.get("report")).trim(),
        reproduction: argv, mode: form.get("mode"), fixture});
      if (pending.current?.body !== body) pending.current = {body, key: crypto.randomUUID()};
      const result = await api<{id: string}>("/runs", {method: "POST",
        headers: {...actions, "Content-Type": "application/json", "Idempotency-Key": pending.current.key}, body});
      pending.current = null;
      onRun(result.id);
    } catch (failure) {
      setError(String(failure instanceof Error ? failure.message : failure));
    } finally {
      setSending(false);
    }
  }
  return <section className="panel submission">
    <h2>New run</h2>
    <form onSubmit={submit}>
      <label>Repository<input name="repository" placeholder="page_start" required maxLength={500}/></label>
      <label>Bug report<textarea name="report" placeholder="What happened and what should happen?" required minLength={5} maxLength={3000}/></label>
      <label>Reproduction argv <span className="muted">(optional)</span>
        <input name="reproduction" placeholder='["python", "-m", "pytest", "-q"]'/></label>
      <label>Pipeline<select name="mode" defaultValue="parallel"><option value="parallel">Parallel specialists</option>
        <option value="sequential">Sequential specialists</option><option value="single">Single agent</option></select></label>
      <label className="checkbox"><input type="checkbox" name="benchmark"/> Use the fixture’s independent tests</label>
      <button className="primary" disabled={sending}>{sending ? "Submitting…" : "Start run"}</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  </section>;
}

function Graph({run}: {run: Detail}) {
  const investigator = ["repro", "code", "coverage"];
  const columns = run.request.mode === "single" ? [["intake"], ["repro"], ["baseline"], ["author"], ["verify"], ["judge"]]
    : [["intake"], ["plan"], ...(run.request.mode === "parallel" ? [investigator] : investigator.map(n => [n])),
      ["evidence"], ["baseline"], ["author"], ["verify"], ["judge"]];
  const labels: Record<string, string> = {
    intake: "Intake", plan: "Plan", repro: "Reproduction", code: "Code", coverage: "Tests",
    evidence: "Evidence", baseline: "Baseline", author: "Patch", verify: "Verify", judge: "Judge",
  };
  function latest(node: string) {
    return run.tasks.filter(task => task.id === node || task.id.match(new RegExp(`^${node}/[0-9]+$`))).at(-1);
  }
  return <section className="panel">
    <h2>Execution graph</h2>
    <div className="graph" aria-label="Execution stages">
      {columns.map(column => <div className="stage" key={column.join("-")}>{column.map(node => {
        const task = latest(node);
        return <div className="node" key={node}>
          <strong>{labels[node]}</strong>
          <Status value={task?.status ?? "pending"}/>
          {task && <small>{task.attempts} {task.attempts === 1 ? "attempt" : "attempts"}</small>}
        </div>;
      })}</div>)}
    </div>
    {run.checkpoint_id && <p className="muted checkpoint">Checkpoint <code>{run.checkpoint_id}</code></p>}
  </section>;
}

function VerificationView({baseline, final}: {baseline: Record<string, Check>; final?: Verification}) {
  const names = [...new Set([...Object.keys(baseline), ...Object.keys(final?.checks ?? {})])];
  if (!names.length && !final?.policy_failure) return null;
  const show = (check?: Check) => check ? <><Status value={check.status}/> <small>{check.seconds.toFixed(2)} s</small></> : "—";
  return <section className="panel">
    <h2>Verification</h2>
    {final?.policy_failure && <p className="error">{final.policy_failure}</p>}
    {names.length > 0 && <table><thead><tr><th>Check</th><th>Baseline</th><th>Candidate</th></tr></thead><tbody>
      {names.map(name => <tr key={name}><th scope="row">{name === "hidden" ? "Independent tests" : readable(name)}</th>
        <td>{show(baseline[name])}</td><td>{show(final?.checks?.[name])}</td></tr>)}
    </tbody></table>}
    {final?.regressions?.length ? <p className="error">Regressions in {final.regressions.join(", ")}</p> : null}
    {Object.entries(final?.checks ?? {}).filter(([_, check]) => check.output && check.status !== "pass").map(([name, check]) =>
      <details key={name}><summary>{readable(name)} output</summary><pre>{check.output}</pre></details>)}
  </section>;
}

function RunDetail({id, onChange}: {id: string; onChange: () => void}) {
  const [run, setRun] = useState<Detail>();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [baseline, setBaseline] = useState<Record<string, Check>>({});
  const [diff, setDiff] = useState("");
  const [candidate, setCandidate] = useState<Verification>();
  const [action, setAction] = useState(false);
  const location = `/runs/${id}`;
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let revision = 0;
    const refresh = () => {
      const ticket = ++revision;
      api<Detail>(location).then(value => {
        if (alive && ticket === revision) setRun(value);
      }).catch(failure => {if (alive) setError(failure.message);});
    };
    refresh();
    const stream = new EventSource(`${location}/events`);
    stream.onopen = () => setConnected(true);
    stream.onerror = () => setConnected(false);
    stream.onmessage = message => {
      const event: RunEvent = JSON.parse(message.data);
      setEvents(current => current.some(item => item.seq === event.seq) ? current : [...current, event]);
      clearTimeout(timer);
      timer = setTimeout(refresh, 150);
      if (event.kind === "run_finished") onChange();
    };
    return () => {alive = false; clearTimeout(timer); stream.close();};
  }, [location, onChange]);
  const artifactUrl = (name: string) => `${location}/artifacts/${encodeURIComponent(name)}`;
  const diffName = run?.result?.verification?.diff ?? run?.artifacts.filter(item => item.name.endsWith(".diff")).at(-1)?.name;
  const baselineName = run?.artifacts.find(item => item.name === "baseline.json")?.name;
  const candidateName = run?.artifacts.filter(item => /^candidate-\d+\.json$/.test(item.name)).at(-1)?.name;
  useEffect(() => {
    if (!baselineName) return;
    const control = new AbortController();
    api<Record<string, Check>>(`${location}/artifacts/${baselineName}`, {signal: control.signal})
      .then(setBaseline).catch(failure => {if (!control.signal.aborted) setError(failure.message);});
    return () => control.abort();
  }, [baselineName, location]);
  useEffect(() => {
    if (!candidateName) return;
    const control = new AbortController();
    api<Verification>(`${location}/artifacts/${candidateName}`, {signal: control.signal})
      .then(setCandidate).catch(failure => {if (!control.signal.aborted) setError(failure.message);});
    return () => control.abort();
  }, [candidateName, location]);
  useEffect(() => {
    if (!diffName) return;
    const control = new AbortController();
    fetch(`${location}/artifacts/${encodeURIComponent(diffName)}`, {signal: control.signal})
      .then(response => {if (!response.ok) throw new Error("Could not load diff"); return response.text();})
      .then(setDiff).catch(failure => {if (!control.signal.aborted) setError(failure.message);});
    return () => control.abort();
  }, [diffName, location]);
  async function command(name: "cancel" | "resume") {
    setAction(true);
    setError("");
    try {
      await api(`${location}/${name}`, {method: "POST", headers: actions});
      setRun(await api<Detail>(location));
      onChange();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setAction(false);
    }
  }
  if (!run) return <section className="panel"><p role="status">{error || "Loading run…"}</p></section>;
  const elapsed = run.started_at && run.finished_at ? ((Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000).toFixed(1) : null;
  return <>
    <section className="panel overview">
      <div className="panel-title"><h2>{run.request.repository}</h2><Status value={run.status}/></div>
      <p>{run.request.report}</p>
      <div className="metadata"><span>{readable(run.request.mode)}</span>{elapsed && <span>{elapsed} s</span>}
        <span>{run.input_tokens + run.output_tokens} reported tokens</span>
        <span>{run.budget_used} / {run.request.tokens} accounted</span></div>
      {run.result?.diagnosis && <><h3>Diagnosis</h3><p>{run.result.diagnosis}</p></>}
      {run.result?.rationale && <p className="muted">{run.result.rationale}</p>}
      {run.result?.reason && <p>{run.result.reason}</p>}
      {run.result?.evidence && Object.keys(run.result.evidence).length > 0 &&
        <details><summary>Investigator findings and disagreements</summary><pre>{JSON.stringify(run.result.evidence, null, 2)}</pre></details>}
      {!terminal.has(run.status) && <div className="buttons">
        <button disabled={action || run.cancel_requested} onClick={() => command("cancel")}>{run.cancel_requested ? "Cancelling…" : "Cancel run"}</button>
        {run.status === "paused" && <button disabled={action} onClick={() => command("resume")}>Resume</button>}
      </div>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
    <Graph run={run}/>
    <VerificationView baseline={baseline} final={run.result?.verification ?? candidate}/>
    {diffName && <section className="panel"><div className="panel-title"><h2>Reviewable diff</h2>
      <a href={artifactUrl(diffName)} download={diffName}>Download diff</a></div>
      <pre className="diff">{diff.split("\n").map((line, index) =>
        <span className={line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : ""} key={index}>{line}{"\n"}</span>)}</pre>
    </section>}
    <section className="panel"><div className="panel-title"><h2>Execution timeline</h2>
      <span className="muted">{connected ? "Live" : "Reconnecting"}</span></div>
      <ol className="timeline">{events.map(event => <li key={event.seq}>
        <time dateTime={event.at}>{stamp(event.at)}</time><div><strong>{readable(event.kind)}</strong>
        <span>{Object.entries(event.data).map(([key, value]) => `${readable(key)}: ${String(value)}`).join(" · ")}</span></div>
      </li>)}</ol>
    </section>
  </>;
}

function App() {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selected, setSelected] = useState(() => new URLSearchParams(window.location.search).get("run") ?? "");
  const [error, setError] = useState("");
  const reload = useRef(() => {
    api<RunSummary[]>("/runs").then(value => {setRuns(value); setError("");}).catch(failure => setError(failure.message));
  }).current;
  useEffect(() => {reload(); const timer = setInterval(reload, 5000); return () => clearInterval(timer);}, [reload]);
  function select(id: string) {
    setSelected(id);
    window.history.replaceState(null, "", `?run=${encodeURIComponent(id)}`);
    reload();
  }
  return <>
    <header><div className="brand"><span aria-hidden="true">◈</span> PatchPilot</div><span className="muted">Local repair dashboard</span></header>
    <main><aside><Submission onRun={select}/><section className="panel history"><h2>Recent runs</h2>
      {error && <p className="error" role="alert">{error}</p>}
      {!runs.length && !error && <p className="muted">No runs yet.</p>}
      {runs.map(run => <button key={run.id} className={run.id === selected ? "selected" : ""}
        onClick={() => select(run.id)} aria-pressed={run.id === selected}>
        <strong>{run.report}</strong><span><Status value={run.status}/> {stamp(run.created_at)}</span>
      </button>)}
    </section></aside>
    <div className="content">{selected ? <RunDetail key={selected} id={selected} onChange={reload}/>
      : <section className="panel empty"><h1>Review a repair run</h1><p>Select a run or submit a repository and bug report.</p></section>}</div></main>
  </>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><App/></StrictMode>);
