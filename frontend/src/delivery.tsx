import React, { useEffect, useRef, useState } from "react";
import { authorizedFetch } from "./auth";
import { download } from "./knowledge";

type Api = <T>(path: string, method?: string, body?: unknown) => Promise<T>;
const deliveryStages = [
  ["design", "Technical design"],
  ["development", "Development"],
  ["review", "Code review"],
  ["tests", "Test automation"],
] as const;
type Stage = typeof deliveryStages[number][0];
type Entry = {
  artifact: Record<string, unknown> & { files?: Record<string, string>;
    file_plan?: { path: string; purpose: string }[] };
  mode: string;
  origin?: string;
  status: string;
  diffs?: Record<string, string>;
  traceability?: { criterion_id: string; requirement_ids: string[]; scenario: string; test: string }[];
  result?: { status: string; output: string; passed: boolean; unreported_tests?: string[];
    outcomes?: Record<string, string> };
};
type Workflow = {
  revision: number;
  blockers: string[];
  stages: Partial<Record<Stage, Entry>>;
  export_warning?: string;
  publications: { number: number; mode: string; status: string; draft: boolean; branch: string; url?: string }[];
};
type Incident = {
  id: string;
  title: string;
  status: string;
  severity: string;
  history: { actor: string; status: string; note: string; at: number }[];
};

function wrapText(value: string, maxChars: number, maxLines = 2) {
  const lines: string[] = [];
  for (const word of value.trim().split(/\s+/)) {
    if (!word) continue;
    const last = lines.length - 1;
    const candidate = last >= 0 ? `${lines[last]} ${word}` : word;
    if (candidate.length <= maxChars) {
      if (last < 0) lines.push(candidate);
      else lines[last] = candidate;
    } else if (lines.length < maxLines) {
      lines.push(word.length > maxChars ? `${word.slice(0, maxChars - 1)}…` : word);
    } else {
      lines[maxLines - 1] = `${lines[maxLines - 1].slice(0, maxChars - 1)}…`;
      break;
    }
  }
  return lines;
}

function ArchitectureDiagram({ architecture, files, runId }: {
  architecture: string;
  files: { path: string; purpose: string }[];
  runId: string;
}) {
  const diagram = useRef<SVGSVGElement>(null);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");
  const entryPoint = files.find((file) => file.path === "app.py") ?? files[0];
  const modules = files.filter((file) => file !== entryPoint);
  const rows = Math.ceil(modules.length / 2);
  const width = 960;
  const height = 220 + rows * 120;
  const summary = wrapText(architecture.replace(/\s+/g, " "), 112, 2);
  const entryPurpose = wrapText(entryPoint.purpose, 92, 2);

  async function downloadPng() {
    setDownloading(true);
    setError("");
    let imageUrl: string | undefined;
    try {
      if (!diagram.current) throw Error("Architecture preview is not available.");
      const svg = new XMLSerializer().serializeToString(diagram.current);
      imageUrl = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
      const image = new Image();
      image.src = imageUrl;
      await image.decode();

      const scale = 2;
      const canvas = document.createElement("canvas");
      canvas.width = width * scale;
      canvas.height = height * scale;
      const context = canvas.getContext("2d");
      if (!context) throw Error("This browser could not create the PNG image.");
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      const png = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob((blob) => blob ? resolve(blob) : reject(Error("PNG export failed.")), "image/png");
      });
      download(`architecture-${runId}.png`, png);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (imageUrl) URL.revokeObjectURL(imageUrl);
      setDownloading(false);
    }
  }

  return <div className="architecture-preview">
    <div className="row">
      <div>
        <h4>Architecture diagram</h4>
        <p>Generated from the design summary and approved file plan.</p>
      </div>
      <button type="button" disabled={downloading} onClick={() => void downloadPng()}>
        {downloading ? "Preparing PNG…" : "Download PNG"}
      </button>
    </div>
    <div className="architecture-image">
      <svg ref={diagram} xmlns="http://www.w3.org/2000/svg" viewBox={`0 0 ${width} ${height}`}
        role="img" aria-label="Generated application architecture diagram">
        <rect width={width} height={height} rx="18" fill="#11151b" />
        <text x="36" y="46" fill="#e7edf5" fontSize="24" fontWeight="700">Application architecture</text>
        {summary.map((line, index) =>
          <text key={index} x="36" y={76 + index * 22} fill="#a0adbd" fontSize="14">{line}</text>)}
        <rect x="36" y="124" width="888" height="76" rx="12" fill="#243b56" stroke="#4388dc" />
        <text x="58" y="154" fill="#72aef2" fontSize="11" fontWeight="700" letterSpacing="1">
          ENTRY POINT
        </text>
        <text x="58" y="180" fill="#f3f7fc" fontSize="17" fontWeight="700">{entryPoint.path}</text>
        {entryPurpose.map((line, index) =>
          <text key={index} x="300" y={158 + index * 20} fill="#d0dbea" fontSize="13">{line}</text>)}
        {modules.map((file, index) => {
          const x = 36 + (index % 2) * 450;
          const y = 218 + Math.floor(index / 2) * 120;
          const label = file.path.length > 42 ? `${file.path.slice(0, 41)}…` : file.path;
          return <g key={file.path}>
            <rect x={x} y={y} width="438" height="96" rx="12" fill="#1b222c" stroke="#3a485a" />
            <circle cx={x + 24} cy={y + 25} r="5" fill="#72aef2" />
            <text x={x + 40} y={y + 30} fill="#e7edf5" fontSize="15" fontWeight="650">{label}</text>
            {wrapText(file.purpose, 53, 2).map((line, lineIndex) =>
              <text key={lineIndex} x={x + 22} y={y + 58 + lineIndex * 19}
                fill="#a0adbd" fontSize="12">{line}</text>)}
          </g>;
        })}
      </svg>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
  </div>;
}

function usePanel<T>(api: Api, path: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  useEffect(() => {
    let active = true;
    api<T>(path).then((value) => active && setData(value))
      .catch((e) => active && setError(e.message)).finally(() => active && setBusy(false));
    return () => { active = false; };
  }, [api, path]);

  async function submit(url: string, method: string, body?: unknown) {
    setBusy(true);
    setError("");
    try {
      setData(await api<T>(url, method, body));
      return true;
    } catch (e) {
      setError(String(e));
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { data, busy, error, submit };
}

export function Delivery({ api, path, runId }: { api: Api; path: string; runId: string }) {
  const { data, busy, error, submit } = usePanel<Workflow>(api, path);
  const [mode, setMode] = useState("mock");
  const [editing, setEditing] = useState<Stage | null>(null);
  const [draft, setDraft] = useState("");
  const [editError, setEditError] = useState("");
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const blocked = !data || data.blockers.length > 0;
  const readyToPublish = !blocked && deliveryStages.every(([stage]) => data.stages[stage]?.status === "approved");
  async function update(stage: Stage, action: string, artifact?: unknown) {
    if (data && await submit(path, "POST", { stage, action, revision: data.revision, artifact })) {
      setEditing(null);
    }
  }

  async function downloadCode() {
    setDownloading(true);
    setDownloadError("");
    try {
      const response = await authorizedFetch(path + "/code.zip");
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw Error(typeof body.detail === "string" ? body.detail : `Download failed (${response.status})`);
      }
      download(`generated-code-${runId}.zip`, await response.blob());
    } catch (err) {
      setDownloadError(String(err));
    } finally {
      setDownloading(false);
    }
  }

  return <section aria-busy={busy}>
    <h2>Greenfield delivery</h2>
    <p>Approve the BRD/PRD requirements and stories, then design and build a new Python application.</p>
    {data?.blockers.map((blocker) => <p key={blocker}>{blocker}</p>)}
    {error && <p role="alert" className="error">{error}</p>}
    {data?.export_warning && <p role="status">{data.export_warning}</p>}
    {data?.stages.development && <button type="button" disabled={busy || downloading || blocked}
      onClick={() => void downloadCode()}>
      {downloading ? "Downloading…" : "Download generated code (ZIP)"}
    </button>}
    {downloadError && <p role="alert" className="error">{downloadError}</p>}
    {deliveryStages.map(([stage, label], index) => {
      const entry = data?.stages[stage];
      const enabled = !blocked && !busy && deliveryStages.slice(0, index)
        .every(([prior]) => data?.stages[prior]?.status === "approved");
      return <article key={stage}>
        <h3>{label}</h3>
        <p>{entry ? entry.status + " · " + (entry.origin === "mock" ? "Simulated" : entry.mode) : "Waiting for generation"}</p>
        <div className="actions">
          <button disabled={!enabled} onClick={() => void update(stage, "generate")}>
            {entry ? "Regenerate" : "Generate"}</button>
          {entry && <>
            <button disabled={!enabled} onClick={() => {
              setEditing(stage);
              setDraft(JSON.stringify(entry.artifact, null, 2));
              setEditError("");
            }}>Edit</button>
            <button disabled={!enabled || entry.status === "approved" ||
              (stage === "tests" && !entry.result?.passed)}
              onClick={() => void update(stage, "approve")}>Approve</button>
            <button disabled={!enabled || entry.status === "rejected"}
              onClick={() => void update(stage, "reject")}>Reject</button>
            {stage === "tests" && <button disabled={!enabled}
              onClick={() => void update(stage, "execute")}>Run isolated tests</button>}
          </>}
        </div>
        {editing === stage && <form onSubmit={(event) => {
          event.preventDefault();
          let artifact: unknown;
          try { artifact = JSON.parse(draft); }
          catch { setEditError("Enter valid JSON."); return; }
          setEditError("");
          void update(stage, "edit", artifact);
        }}>
          <label>Artifact JSON<textarea rows={12} value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
          {editError && <p role="alert">{editError}</p>}
          <button disabled={!enabled}>Save draft</button>
          <button type="button" onClick={() => setEditing(null)}>Cancel</button>
        </form>}
        {typeof entry?.artifact.architecture === "string" && <p>{entry.artifact.architecture}</p>}
        {stage === "design" && typeof entry?.artifact.architecture === "string"
          && Array.isArray(entry.artifact.file_plan) && entry.artifact.file_plan.length > 0
          && <ArchitectureDiagram
            architecture={entry.artifact.architecture}
            files={entry.artifact.file_plan}
            runId={runId}
          />}
        {Array.isArray(entry?.artifact.findings) && <ul>{entry.artifact.findings.map((finding, index) =>
          <li key={index}>{String(finding)}</li>)}</ul>}
        {entry?.artifact.file_plan && <ul>{entry.artifact.file_plan.map((file) =>
          <li key={file.path}><code>{file.path}</code> · {file.purpose}</li>)}</ul>}
        {Object.entries(entry?.artifact.files ?? {}).map(([name, code]) =>
          <details key={name}><summary>{name}</summary><pre>{code}</pre>
            {entry?.diffs?.[name] && <><h4>New file diff</h4><pre>{entry.diffs[name]}</pre></>}</details>)}
        {entry?.traceability?.length && <details><summary>Requirement-to-test traceability</summary>
          <ul>{entry.traceability.map((row, index) => <li key={index}>
            {row.requirement_ids.join(", ")} · {row.criterion_id} · {row.scenario} · {row.test}
            {entry.result && " · " + (entry.result.outcomes?.[row.test] ?? "No result")}
          </li>)}</ul></details>}
        {entry?.result && <details open><summary>Test execution · {entry.result.status}</summary>
          <pre>{entry.result.output}</pre>
          {!!entry.result.unreported_tests?.length && <p>Missing passing test results for {entry.result.unreported_tests.join(", ")}</p>}
        </details>}
      </article>;
    })}
    <article>
      <h3>GitHub pull request</h3>
      <label>Mode<select value={mode} onChange={(event) => setMode(event.target.value)}>
        <option value="mock">Mock (local JSON)</option><option value="real">Real GitHub</option>
      </select></label>
      <button disabled={busy || !readyToPublish} onClick={() => {
        if (data && (mode === "mock" || window.confirm("Send the approved files to the configured GitHub repository?"))) {
          void submit(path + "/pull-request", "POST", { mode, revision: data.revision });
        }
      }}>Create draft PR</button>
      {data?.publications.map((pr, index) => <p key={index}>{pr.mode} · {pr.status} · {pr.branch} · {pr.url
        ? <a href={pr.url} target="_blank" rel="noreferrer">PR #{pr.number}</a>
        : "PR #" + pr.number}</p>)}
    </article>
  </section>;
}

const stages = ["open", "investigating", "mitigated", "resolved"];

export function Incidents({ api, path }: { api: Api; path: string }) {
  const { data, busy, error, submit } = usePanel<Incident[]>(api, path);
  return <section aria-busy={busy}>
    <h2>Incident log</h2>
    {error && <p role="alert" className="error">{error}</p>}
    <form onSubmit={async (event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const fields = new FormData(form);
      if (await submit(path, "POST", {
        title: fields.get("title"), severity: fields.get("severity"), details: fields.get("details"),
      })) form.reset();
    }}>
      <label>Title<input name="title" required maxLength={200} /></label>
      <label>Severity<select name="severity" defaultValue="SEV3">
        <option>SEV1</option><option>SEV2</option><option>SEV3</option>
      </select></label>
      <label>Incident details<textarea name="details" required maxLength={4000} /></label>
      <button disabled={busy}>Log incident</button>
    </form>
    {data?.map((item) => <article key={item.id}>
      <h3>{item.title}</h3>
      <p>{item.severity} · {item.status}</p>
      <ol>{item.history.map((entry, index) => <li key={index}>
        {new Date(entry.at * 1000).toLocaleString()} · {entry.actor} · {entry.status}
        <p>{entry.note}</p>
      </li>)}</ol>
      {item.status !== "resolved" && <form key={item.status} onSubmit={async (event) => {
        event.preventDefault();
        const fields = new FormData(event.currentTarget);
        await submit(path + "/" + item.id, "PATCH", { status: fields.get("status"), note: fields.get("note") });
      }}>
        <label>New status<select name="status">
          {stages.slice(stages.indexOf(item.status) + 1).map((stage) => <option key={stage}>{stage}</option>)}
        </select></label>
        <label>Update note<textarea name="note" required maxLength={4000} /></label>
        <button disabled={busy}>Update incident</button>
      </form>}
    </article>)}
  </section>;
}
