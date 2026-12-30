import React, { useEffect, useId, useRef, useState } from "react";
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
const developmentLabels = {
  not_started: "Development not started",
  draft: "Code generated · Awaiting approval",
  approved: "Development approved",
  rejected: "Development rejected",
  blocked: "Development on hold",
};
type DevelopmentStatus = keyof typeof developmentLabels;
type DeliverySummary = { id: string; title: string; development_status?: DevelopmentStatus };
type DeliveryItem = DeliverySummary & (
  { kind: "story"; acceptance_criteria: string[] } | { kind: "task"; description: string }
);
type Diagram = {
  kind: string;
  title: string;
  nodes: { id: string; label: string }[];
  edges: { source: string; target: string; label: string }[];
};
const designSections = [
  ["interfaces", "Interfaces and inputs"], ["data", "Data and storage"], ["rules", "Business rules and processing"],
  ["reliability", "Errors, security and operations"], ["verification", "Verification plan"],
] as const;
type Entry = {
  artifact: Record<string, unknown> & { files?: Record<string, string>;
    file_plan?: { path: string; purpose: string }[];
    details?: Record<typeof designSections[number][0], string>;
    coverage?: { requirement: string; approach: string; files: string[] }[];
    diagrams?: Diagram[] };
  mode: string;
  origin?: string;
  status: "draft" | "approved" | "rejected";
  diffs?: Record<string, string>;
  traceability?: { criterion_id: string; requirement_ids: string[]; scenario: string; test: string }[];
  result?: { status: string; output: string; passed: boolean; unreported_tests?: string[];
    outcomes?: Record<string, string> };
};
type Workflow = {
  revision: number;
  story_id?: string;
  task_id?: string;
  assignee?: string | null;
  approved_stories?: (DeliverySummary & { acceptance_criteria: string[] })[];
  approved_tasks?: (DeliverySummary & { description: string })[];
  blockers: string[];
  design_scope?: { documents: string[]; requirements: { ref: string; text: string }[]; warning: string | null };
  stages: Partial<Record<Stage, Entry>>;
  export_warning?: string;
  publications: { number: number; mode: string; status: string; draft: boolean; branch: string; url?: string }[];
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

function diagramRows(view: Diagram) {
  let pending = view.nodes;
  const rows: Diagram["nodes"][] = [];
  while (pending.length) {
    const remaining = new Set(pending.map((node) => node.id));
    const waiting = new Set(view.edges.filter((edge) => edge.source !== edge.target && remaining.has(edge.source))
      .map((edge) => edge.target));
    const ready = pending.filter((node) => !waiting.has(node.id));
    // In a cycle, start at the first remaining node and draw the feedback edges separately.
    const row = ready.length ? ready.slice(0, 3) : pending.slice(0, 1);
    const placed = new Set(row.map((node) => node.id));
    rows.push(row);
    pending = pending.filter((node) => !placed.has(node.id));
  }
  return rows;
}

function ArchitectureDiagram({ view, runId }: { view: Diagram; runId: string }) {
  const svgRef = useRef<SVGSVGElement>(null);
  const arrowId = useId();
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");
  const width = 960;
  const nodeWidth = 218;
  const nodeHeight = 70;
  const rows = diagramRows(view);
  const height = 188 + (rows.length - 1) * 145;
  const positions = new Map(rows.flatMap((nodes, row) => nodes.map((node, index) => [node.id, {
    x: width / 2 + (index - (nodes.length - 1) / 2) * 284, y: 86 + row * 145, row,
  }] as const)));

  async function downloadPng() {
    setDownloading(true);
    setError("");
    let imageUrl: string | undefined;
    try {
      if (!svgRef.current) throw Error("Diagram preview is not available.");
      const svg = new XMLSerializer().serializeToString(svgRef.current);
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
      download(`${view.kind}-${runId}.png`, png);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (imageUrl) URL.revokeObjectURL(imageUrl);
      setDownloading(false);
    }
  }

  return <details className="architecture-preview">
    <summary>{view.title}</summary>
    <button type="button" disabled={downloading} onClick={() => void downloadPng()}>
      {downloading ? "Preparing PNG…" : "Download PNG"}
    </button>
    <div className="architecture-image">
      <svg ref={svgRef} xmlns="http://www.w3.org/2000/svg" width={width} height={height}
        viewBox={`0 0 ${width} ${height}`} fontFamily="system-ui, sans-serif" role="img" aria-label={view.title}>
        <rect width={width} height={height} fill="#101820" />
        <text x="34" y="47" fill="#f1f5f9" fontSize="23" fontWeight="700">{view.title}</text>
        <defs><marker id={arrowId} markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
          <path d="M0 0 L8 4 L0 8 Z" fill="#8fc6ff" />
        </marker></defs>
        {view.edges.map((edge) => {
          const from = positions.get(edge.source);
          const to = positions.get(edge.target);
          if (!from || !to) return null;
          const forward = from.row < to.row;
          const direction = forward ? 1 : -1;
          const startY = from.y + (forward ? nodeHeight : 0);
          const endY = to.y + (forward ? -3 : nodeHeight + 3);
          const mid = (startY + endY) / 2;
          const adjacent = to.row === from.row + 1;
          const loop = edge.source === edge.target;
          const right = from.x + nodeWidth / 2;
          const leftRail = (from.x + to.x) / 2 < width / 2;
          const rail = leftRail ? 34 : width - 34;
          const line = loop ? `M${right},${from.y + 19} h28 v32 h-25`
            : adjacent ? `M${from.x},${startY} C${from.x},${mid} ${to.x},${mid} ${to.x},${endY}`
              : `M${from.x},${startY} v${direction * 18} H${rail} V${endY - direction * 15} H${to.x} V${endY}`;
          return <g key={JSON.stringify([edge.source, edge.target])}>
            <path d={line} fill="none" stroke="#8fc6ff" strokeWidth="1.8" markerEnd={`url(#${arrowId})`} />
            {edge.label && <text x={loop ? right : adjacent ? (from.x + to.x) / 2 : rail + (leftRail ? 8 : -8)}
              y={loop ? from.y - 8 : adjacent ? mid - 8 : startY + direction * 18 - 5}
              textAnchor={adjacent || loop ? "middle" : leftRail ? "start" : "end"} fontSize="12" fill="#b9d9f9"
              stroke="#101820" strokeWidth="4" paintOrder="stroke">{edge.label}</text>}
          </g>;
        })}
        {view.nodes.map((node) => {
          const position = positions.get(node.id)!;
          const lines = wrapText(node.label, 24, 3);
          return <g key={node.id}>
            <rect x={position.x - nodeWidth / 2} y={position.y} width={nodeWidth} height={nodeHeight}
              rx="10" fill={position.row === 0 ? "#244461" : "#1b2937"} stroke="#78a5cc" />
            <text x={position.x} y={position.y + nodeHeight / 2 + 5 - (lines.length - 1) * 9}
              textAnchor="middle" fill="#f1f5f9" fontSize="15" fontWeight="600">
              {lines.map((line, index) => <tspan key={index} x={position.x} dy={index === 0 ? 0 : 18}>{line}</tspan>)}
            </text>
          </g>;
        })}
      </svg>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
  </details>;
}

function TechnicalDesign({ artifact, scope, runId }: { artifact: Entry["artifact"]; scope?: Workflow["design_scope"]; runId: string }) {
  const requirements = new Map(scope?.requirements.map((item) => [item.ref, item.text]));
  const files = artifact.file_plan ?? [];
  const diagrams = artifact.diagrams ?? [];
  const entryPoint = files.find((file) => file.path === "app.py");
  const modules = files.filter((file) => file !== entryPoint);
  const legacyView: Diagram = {
    kind: "module-plan", title: "Saved module plan",
    nodes: [{ id: "entry", label: entryPoint?.path ?? "Application" },
      ...(modules.length ? modules.map((file) => ({ id: file.path, label: file.path }))
        : [{ id: "module", label: "Application logic" }])],
    edges: modules.length ? modules.map((file) => ({ source: "entry", target: file.path, label: "" }))
      : [{ source: "entry", target: "module", label: "" }],
  };
  return <>
    {typeof artifact.architecture === "string" && <p className="design-description">{artifact.architecture}</p>}
    {artifact.details && <details>
      <summary>Technical details</summary>
      {designSections.map(([key, label]) => <div key={key}>
        <h4>{label}</h4>
        <p className="design-description">{artifact.details?.[key]}</p>
      </div>)}
    </details>}
    <h4>Architecture diagrams</h4>
    {diagrams.length ? diagrams.map((view) => <ArchitectureDiagram key={view.kind} view={view} runId={runId} />)
      : <ArchitectureDiagram view={legacyView} runId={runId} />}
    {artifact.coverage?.length ? <details>
      <summary>Requirement design mapping ({artifact.coverage.length})</summary>
      <ol className="design-coverage">
        {artifact.coverage.map((row) => <li key={row.requirement}>
          <strong>{requirements.get(row.requirement) ?? row.requirement}</strong>
          <p>{row.approach}</p>
          {row.files.map((file) => <code key={file}>{file}</code>)}
        </li>)}
      </ol>
    </details> : <p>Regenerate this design to add requirement mapping and project diagrams.</p>}
    {!!files.length && <details>
      <summary>Python file plan</summary>
      <ul>{files.map((file) => <li key={file.path}><code>{file.path}</code> · {file.purpose}</li>)}</ul>
    </details>}
  </>;
}

function usePanel<T>(api: Api, path: string | null, refreshKey?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  useEffect(() => {
    setData(null);
    setError("");
    if (!path) {
      setBusy(false);
      return;
    }
    setBusy(true);
    let active = true;
    api<T>(path).then((value) => active && setData(value))
      .catch((e) => active && setError(e.message)).finally(() => active && setBusy(false));
    return () => { active = false; };
  }, [api, path, refreshKey]);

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

function ProjectCode({ api, path, refreshKey }: { api: Api; path: string; refreshKey: number }) {
  const [open, setOpen] = useState(false);
  const { data, busy, error } = usePanel<{
    id: string; title: string; kind?: "task"; development_status: DevelopmentStatus; files: Record<string, string>;
  }[]>(api, open ? path : null, refreshKey);
  return <article>
    <details onToggle={(event) => {
      if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
    }}>
      <summary><strong>Project code</strong></summary>
      {busy && <p role="status">Loading project code…</p>}
      {error && <p role="alert" className="error">{error}</p>}
      {data?.length === 0 && <p>Generate development code for a story or task to see its files here.</p>}
      {data?.map((item) => <details className="project-code-story" key={`${item.kind ?? "story"}:${item.id}`}>
        <summary>{item.kind === "task" && "Task · "}{item.title} · {developmentLabels[item.development_status]}</summary>
        {Object.entries(item.files).sort(([left], [right]) => left.localeCompare(right)).map(([filename, code]) =>
          <details key={filename}>
            <summary>{filename}</summary>
            <pre><code>{code}</code></pre>
          </details>)}
      </details>)}
    </details>
  </article>;
}

export function Delivery({ api, path, runId }: { api: Api; path: string; runId: string }) {
  const project = usePanel<Workflow>(api, path);
  const [selectedKey, setSelectedKey] = useState("");
  const supported = Array.isArray(project.data?.approved_stories);
  const groups: { label: string; items: DeliveryItem[] }[] = [
    { label: "Stories", items: (project.data?.approved_stories ?? []).map((item) => ({ ...item, kind: "story" })) },
    { label: "Tasks", items: (project.data?.approved_tasks ?? []).map((item) => ({ ...item, kind: "task" })) },
  ];
  const items = groups.flatMap((group) => group.items);
  const selected = items.find((item) => `${item.kind}:${item.id}` === selectedKey);
  const itemQuery = selected ? `?${selected.kind}_id=${encodeURIComponent(selected.id)}` : "";
  const lane = usePanel<Workflow>(api, selected ? path + itemQuery : null, project.data?.revision);
  const delivery = selected && lane.data?.[`${selected.kind}_id`] === selected.id ? lane.data : null;
  const development = delivery?.stages.development;
  const selectedStatus = delivery
    ? development && delivery.blockers.length ? "blocked" : development?.status ?? "not_started"
    : selected?.development_status;
  const busy = project.busy || lane.busy;
  const [mode, setMode] = useState("mock");
  const [editing, setEditing] = useState<Stage | null>(null);
  const [draft, setDraft] = useState("");
  const [editError, setEditError] = useState("");
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const [projectCodeRevision, setProjectCodeRevision] = useState(0);
  const readyToPublish = delivery && !delivery.blockers.length
    && deliveryStages.every(([stage]) => delivery.stages[stage]?.status === "approved");
  async function update(stage: Stage, action: string, artifact?: unknown) {
    const panel = stage === "design" ? project : lane;
    const data = stage === "design" ? project.data : delivery;
    const destination = stage === "design" ? path : path + itemQuery;
    if (data && await panel.submit(destination, "POST", { stage, action, revision: data.revision, artifact })) {
      setEditing(null);
      setProjectCodeRevision((value) => value + 1);
      if (stage === "development") await project.submit(path, "GET");
    }
  }

  async function downloadCode(legacy = false) {
    setDownloading(true);
    setDownloadError("");
    try {
      const response = await authorizedFetch(path + "/code.zip" + (legacy ? "" : itemQuery));
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw Error(typeof body.detail === "string" ? body.detail : `Download failed (${response.status})`);
      }
      download(`generated-code-${legacy ? runId : selected?.id}.zip`, await response.blob());
    } catch (err) {
      setDownloadError(String(err));
    } finally {
      setDownloading(false);
    }
  }

  const workPicker = <article>
    <h3>Approved stories and tasks</h3>
    {items.length ? <label>Choose a story or task to develop
      <select value={selected ? selectedKey : ""} disabled={busy || downloading} onChange={(event) => {
        setSelectedKey(event.target.value);
        setEditing(null);
        setDownloadError("");
      }}>
        <option value="">Select an approved story or task</option>
        {groups.map(({ label, items: group }) => group.length > 0 && <optgroup label={label} key={label}>
          {group.map((item) => {
            const key = `${item.kind}:${item.id}`;
            const status = key === selectedKey ? selectedStatus : item.development_status;
            return <option key={key} value={key}>{item.title}{status && ` — ${developmentLabels[status]}`}</option>;
          })}
        </optgroup>)}
      </select>
    </label> : <p>Approve a story or task in Stories &amp; Tasks to develop it here.</p>}
    {selected && <>
      {selectedStatus && <p aria-live="polite">
        <span className={`badge ${selectedStatus === "not_started" ? "" : `status-${selectedStatus}`}`}>
          {developmentLabels[selectedStatus]}
        </span>
      </p>}
      <details>
        <summary>{selected.title} · {selected.kind === "story" ? "Acceptance criteria" : "Task description"}</summary>
        {selected.kind === "story"
          ? <ol>{selected.acceptance_criteria.map((criterion, index) => <li key={index}>{criterion}</li>)}</ol>
          : <p>{selected.description}</p>}
      </details>
      {delivery && <form key={`${selectedKey}:${delivery.assignee ?? ""}`} className="assignee-form" onSubmit={(event) => {
        event.preventDefault();
        const assignee = String(new FormData(event.currentTarget).get("assignee") ?? "").trim();
        void lane.submit(path + "/assignment" + itemQuery, "PUT", { assignee: assignee || null, revision: delivery.revision });
      }}>
        <label>Assignee (optional)<input name="assignee" maxLength={80} defaultValue={delivery.assignee ?? ""} /></label>
        <button type="submit" disabled={busy || delivery.blockers.length > 0}>Save assignee</button>
      </form>}
      {delivery?.blockers.map((blocker) => <p key={blocker}>{blocker}</p>)}
      {delivery && delivery.stages.design?.status !== "approved" && <p>Approve Technical Design to start development.</p>}
      {delivery?.stages.development && <button type="button" disabled={busy || downloading || delivery.blockers.length > 0}
        onClick={() => void downloadCode()}>{downloading ? "Downloading…" : `Download ${selected.kind} code (ZIP)`}</button>}
    </>}
    {project.data?.stages.development && <details>
      <summary>Previous whole-project code</summary>
      <button type="button" disabled={busy || downloading} onClick={() => void downloadCode(true)}>Download code (ZIP)</button>
    </details>}
  </article>;

  return <section aria-busy={busy}>
    {project.data && !supported && <p role="status">
      Restart the backend and refresh this page to generate Technical Design from draft requirements.
    </p>}
    {supported && project.data?.blockers.map((blocker) => <p key={blocker}>{blocker}</p>)}
    {(project.error || lane.error) && <p role="alert" className="error">{project.error || lane.error}</p>}
    {(delivery?.export_warning || project.data?.export_warning) && <p role="status">{delivery?.export_warning || project.data?.export_warning}</p>}
    {downloadError && <p role="alert" className="error">{downloadError}</p>}
    {deliveryStages.map(([stage, label], index) => {
      if (stage !== "design" && !selected) return null;
      const data = stage === "design" ? project.data : delivery;
      const entry = data?.stages[stage];
      const scope = stage === "design" ? data?.design_scope : undefined;
      const enabled = supported && !!data && !data.blockers.length && !busy && deliveryStages.slice(0, index)
        .every(([prior]) => data?.stages[prior]?.status === "approved");
      const card = <article key={stage}>
        <h3>{label}</h3>
        <p>{entry ? entry.status + " · " + (entry.origin === "mock" ? "Simulated" : entry.mode) : "Waiting for generation"}</p>
        {scope?.warning && <p role="status">{scope.warning}</p>}
        {!!scope?.requirements.length && <p>
          {scope.requirements.length} requirements from {scope.documents.join(", ")}
        </p>}
        <div className="actions">
          <button disabled={!enabled || !!scope?.warning} onClick={() => void update(stage, "generate")}>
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
        {stage === "design" && entry && <TechnicalDesign artifact={entry.artifact} scope={scope} runId={runId} />}
        {Array.isArray(entry?.artifact.findings) && <ul>{entry.artifact.findings.map((finding, index) =>
          <li key={index}>{String(finding)}</li>)}</ul>}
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
      return stage === "design" ? <React.Fragment key={stage}>
        {card}
        {supported && <>
          <ProjectCode api={api} path={path + "/code"} refreshKey={projectCodeRevision} />
          {workPicker}
        </>}
      </React.Fragment> : card;
    })}
    {selected && <article>
      <h3>GitHub pull request</h3>
      <label>Mode<select value={mode} onChange={(event) => setMode(event.target.value)}>
        <option value="mock">Mock (local JSON)</option><option value="real">Real GitHub</option>
      </select></label>
      <button disabled={busy || !readyToPublish} onClick={() => {
        if (delivery && (mode === "mock" || window.confirm(`Send this ${selected.kind}'s approved files to the configured GitHub repository?`))) {
          void lane.submit(path + "/pull-request" + itemQuery, "POST", { mode, revision: delivery.revision });
        }
      }}>Create draft PR</button>
      {delivery?.publications.map((pr, index) => <p key={index}>{pr.mode} · {pr.status} · {pr.branch} · {pr.url
        ? <a href={pr.url} target="_blank" rel="noreferrer">PR #{pr.number}</a>
        : "PR #" + pr.number}</p>)}
    </article>}
  </section>;
}
