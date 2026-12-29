import React, { useEffect, useId, useState } from "react";
import { authorizedFetch } from "./auth";

type Api = <T>(path: string, method?: string, body?: unknown) => Promise<T>;
type ProjectTool = { api: Api; base: string };
type DocumentTool = ProjectTool & { names: string[] };
type Citation = {
  chunk_id: string;
  doc: string;
  section: string;
  version?: number | null;
  page?: number | null;
  sheet?: string | null;
  cell_range?: string | null;
};
type Hit = Citation & { text: string; score: number; scores: Record<string, number>; is_neighbor: boolean };
type Analysis = {
  findings: { id: string; kind: string; description: string; requirement_ids: string[]; status: string }[];
  notes: string[];
};
export type RequirementDetailsData = Analysis & {
  requirements: unknown[];
  citations: Record<string, unknown>;
  scope?: {
    mode: "document" | "query";
    query?: string | null;
    filters: Record<string, unknown>;
    chunks_processed: number;
    selected_document_chunks: number;
  } | null;
};
type Version = { version: number; active: boolean };

const searchMethods = [
  { value: "hybrid", label: "Hybrid" },
  { value: "vector", label: "Semantic" },
  { value: "keyword", label: "Keyword" },
];
const documentTypes = ["BRD", "PRD", "Test", "Other"];
const exportKinds = [
  ["requirements", "Requirements"], ["stories", "Stories"], ["tasks", "Tasks"], ["test_cases", "Test cases"],
] as const;

type HistoryEntry = {
  id: string;
  title: string;
  at?: number;
  item?: string;
  detail?: string;
  actor?: string;
  note?: string;
  status?: string;
};

function useRequest() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(request: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await request();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, run };
}

function RequestError({ error }: { error: string }) {
  return error ? <p className="error" role="alert">{error}</p> : null;
}

function SourceFilters({ names }: { names: string[] }) {
  const id = useId();
  return <details>
    <summary>Source filters</summary>
    <div className="knowledge-grid">
      <div className="knowledge-field">
        <label htmlFor={`${id}-doc`}>Document</label>
        <small id={`${id}-doc-help`}>Choose one file or include all project files.</small>
        <select id={`${id}-doc`} name="doc" aria-describedby={`${id}-doc-help`}>
          <option value="">All documents</option>
          {names.map((name) => <option key={name}>{name}</option>)}
        </select>
      </div>
      <div className="knowledge-field">
        <label htmlFor={`${id}-type`}>Document type</label>
        <small id={`${id}-type-help`}>Limit results to a type such as BRD or PRD.</small>
        <select id={`${id}-type`} name="doc_type" aria-describedby={`${id}-type-help`}>
          <option value="">Any type</option>
          {documentTypes.map((kind) => <option key={kind}>{kind}</option>)}
        </select>
      </div>
    </div>
  </details>;
}

function RetrievalControls({ defaultK }: { defaultK: number }) {
  const id = useId();
  return <details>
    <summary>Retrieval options</summary>
    <div className="knowledge-grid">
      <div className="knowledge-field">
        <label htmlFor={`${id}-method`}>Search method</label>
        <small id={`${id}-method-help`}>Hybrid searches by meaning and keywords.</small>
        <select id={`${id}-method`} name="retrieval_mode" defaultValue="hybrid" aria-describedby={`${id}-method-help`}>
          {searchMethods.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      <div className="knowledge-field">
        <label htmlFor={`${id}-limit`}>Max results</label>
        <small id={`${id}-limit-help`}>Maximum number of matching passages to retrieve.</small>
        <input id={`${id}-limit`} name="k" type="number" min="1" max="50" defaultValue={defaultK}
          aria-describedby={`${id}-limit-help`} required />
      </div>
    </div>
  </details>;
}

function sourceOptions(form: FormData) {
  const options: Record<string, string> = {};
  for (const name of ["doc", "doc_type"]) {
    const value = String(form.get(name) ?? "").trim();
    if (value) options[name] = value;
  }
  return options;
}

function citationLabel(citation: Citation) {
  return [citation.doc, citation.section, citation.version && `version ${citation.version}`,
    citation.page && `page ${citation.page}`, citation.sheet, citation.cell_range].filter(Boolean).join(" · ");
}

export function SourceInspection({ api, base, chunkId, label }: ProjectTool & { chunkId: string; label?: string }) {
  const [source, setSource] = useState<{ text: string; metadata: Record<string, unknown> }>();
  const { busy, error, run } = useRequest();
  const load = () => run(async () => setSource(await api(base + "/sources/" + encodeURIComponent(chunkId))));
  return <details onToggle={(event) => {
    if (event.currentTarget.open && !source && !busy && !error) {
      void load();
    }
  }}>
    <summary>{label ?? `Inspect source ${chunkId}`}</summary>
    {busy && <p role="status">Loading source…</p>}
    <RequestError error={error} />
    {error && <button type="button" onClick={() => void load()}>Retry source lookup</button>}
    {source && <><pre>{source.text}</pre><pre>{JSON.stringify(source.metadata, null, 2)}</pre></>}
  </details>;
}

export function DocumentVersions({ api, base, name }: ProjectTool & { name: string }) {
  const [versions, setVersions] = useState<Version[]>();
  const { busy, error, run } = useRequest();
  const load = () => run(async () =>
    setVersions(await api(base + "/documents/" + encodeURIComponent(name) + "/versions")));
  return <details onToggle={(event) => {
    if (event.currentTarget.open && !versions && !busy && !error) void load();
  }}>
    <summary>Upload history</summary>
    {busy && <p role="status">Loading versions…</p>}
    <RequestError error={error} />
    {error && <button type="button" onClick={() => void load()}>Retry version lookup</button>}
    {versions && <ul>{versions.map((version) => <li key={version.version}>
      Version {version.version} · {version.active ? "Current upload" : "Previous upload"}
    </li>)}</ul>}
  </details>;
}

export function Search({ api, base, names }: DocumentTool) {
  const [hits, setHits] = useState<Hit[]>();
  const search = useRequest();
  return (
    <section><details className="document-tool">
      <summary>Retrieve document</summary>
      <form onSubmit={(event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        setHits(undefined);
        void search.run(async () => setHits(await api(base + "/search", "POST", {
          query: form.get("query"), mode: form.get("retrieval_mode"), k: Number(form.get("k")),
          ...sourceOptions(form),
        })));
      }}>
        <label>Write query<input name="query" required maxLength={4000} /></label>
        <SourceFilters names={names} />
        <RetrievalControls defaultK={5} />
        <button disabled={search.busy || names.length === 0}>{search.busy ? "Searching…" : "Search"}</button>
      </form>
      <RequestError error={search.error} />
      {hits?.length === 0 && <p role="status">No matching chunks.</p>}
      {hits?.map((hit) => <article key={hit.chunk_id}>
        <h3>{citationLabel(hit)}</h3>
        <p>Relevance {hit.score.toFixed(4)}{hit.is_neighbor ? " · Related context" : ""}</p>
        <pre>{hit.text}</pre>
        <details><summary>Ranking details</summary><pre>{JSON.stringify(hit.scores, null, 2)}</pre></details>
        <SourceInspection api={api} base={base} chunkId={hit.chunk_id} label="Inspect source metadata" />
      </article>)}
    </details></section>
  );
}

export function download(filename: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadJson(filename: string, value: unknown) {
  download(filename, new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
}

export function ExtractRequirements({ names, disabled, reextract, submit }: {
  names: string[];
  disabled: boolean;
  reextract: boolean;
  submit: (body: Record<string, unknown>) => void;
}) {
  const [document, setDocument] = useState("");
  const selectedDocument = names.includes(document) ? document : "";
  const fileSelection = <>
    <label>Choose document
      <select value={selectedDocument} onChange={(event) => setDocument(event.target.value)}>
        <option value="">All project documents</option>
        {names.map((name) => <option key={name}>{name}</option>)}
      </select>
    </label>
    <label>Query (optional)
      <input name="query" maxLength={4000} placeholder="For example, invoice approval rules" />
      <small>Extract from matching passages. Leave blank to process the full selection.</small>
    </label>
    <button className="primary" type="submit" disabled={disabled}>Extract requirements</button>
  </>;
  return <form onSubmit={(event) => {
    event.preventDefault();
    const query = String(new FormData(event.currentTarget).get("query") ?? "").trim();
    submit({ mode: query ? "query" : "document", query: query || undefined, doc: selectedDocument || undefined, analyze: true });
  }}>
    {reextract ? <details>
      <summary>Extract requirements again</summary>
      <p>Creates a new run.</p>
      {fileSelection}
    </details> : fileSelection}
  </form>;
}

const findingLabels: Record<string, string> = {
  ambiguous: "Needs clarification",
  incomplete: "Missing detail",
  conflicting: "Possible conflict",
  duplicate: "Possible duplicate",
};

export function RequirementDetails({ report, analyzed, requirementNumbers }: {
  report: RequirementDetailsData;
  analyzed: boolean;
  requirementNumbers: ReadonlyMap<string, number>;
}) {
  const { scope, findings = [], notes = [], requirements = [], citations = {} } = report;
  return <>
    {analyzed && findings.length > 0 && <details className="requirement-suggestions">
      <summary>Review suggestions ({findings.length})</summary>
      <p>Check these suggestions against the original document.</p>
      <ul>{findings.map((finding) => (
        <li key={finding.id}>
          <strong>{findingLabels[finding.kind] ?? "Check this requirement"}</strong>
          {finding.requirement_ids.map((id) => {
            const number = requirementNumbers.get(id);
            return number == null ? null : <React.Fragment key={id}>
              {" · "}<a href={`#requirement-${number}`}>Requirement {number}</a>
            </React.Fragment>;
          })}
          <p>{finding.description.replace(/\bREQ-[a-f0-9]{64}\b/gi, (id) => {
            const number = requirementNumbers.get(id);
            return number == null ? "the linked requirement" : `Requirement ${number}`;
          })}</p>
        </li>
      ))}</ul>
    </details>}
    {notes.some((note) => note.startsWith("Rejected unsupported requirement excerpt")) && (
      <p>Some suggestions were skipped because they could not be matched to the document text.</p>
    )}
    {scope && <button type="button" onClick={() => downloadJson("requirements.json", {
      requirements, findings, notes, scope, citations, analysis_performed: analyzed,
    })}>Download report JSON</button>}
  </>;
}

export function ProjectHistory({ api, base, refreshKey }: ProjectTool & { refreshKey: string }) {
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api<HistoryEntry[]>(base + "/history")
      .then((result) => { if (active) { setEntries(result); setError(""); } })
      .catch((reason) => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [api, base, refreshKey]);

  return <section>
    <h2>Project activity</h2>
    <RequestError error={error} />
    {entries === null && !error && <p role="status">Loading activity…</p>}
    {entries?.length === 0 && <p>No activity yet.</p>}
    {!!entries?.length && <ol className="activity-list">
      {entries.map((entry) => <li key={entry.id}>
        <div className="row">
          <strong>{entry.title}</strong>
          {entry.at && <time dateTime={new Date(entry.at * 1000).toISOString()}>
            {new Date(entry.at * 1000).toLocaleString()}
          </time>}
        </div>
        {entry.item && <p>{entry.item}</p>}
        {(entry.actor || entry.detail || entry.status) && <small>
          {[entry.actor, entry.detail, entry.status].filter(Boolean).join(" · ")}
        </small>}
        {entry.note && <p>{entry.note}</p>}
      </li>)}
    </ol>}
  </section>;
}

export function Exports({ path, counts }: { path: string; counts: Record<typeof exportKinds[number][0], number> }) {
  const { busy, error, run: request } = useRequest();
  return <section>
    <h2>Download CSV files</h2>
    <div className="knowledge-buttons">
      {exportKinds.map(([kind, label]) => <button type="button" key={kind} disabled={busy || counts[kind] === 0}
        onClick={() => void request(async () => {
          const response = await authorizedFetch(path + "/export/" + kind);
          if (!response.ok) throw Error(`Export failed (${response.status})`);
          download(`${kind}.csv`, new Blob([await response.text()], { type: "text/csv;charset=utf-8" }));
        })}>{label} CSV</button>)}
    </div>
    <RequestError error={error} />
  </section>;
}

export function Feedback({ api, base }: ProjectTool) {
  const { busy, error, run } = useRequest();
  const [saved, setSaved] = useState(false);
  return <section>
    <h2>Reviewer feedback</h2>
    <p>Save guidance to this project's long-term memory for future runs.</p>
    <form onSubmit={(event) => {
      event.preventDefault();
      const form = event.currentTarget;
      const text = String(new FormData(form).get("feedback") ?? "").trim();
      if (!text) return;
      setSaved(false);
      void run(async () => {
        await api(base + "/feedback", "POST", { text });
        form.reset();
        setSaved(true);
      });
    }}>
      <label>Feedback for future runs<textarea name="feedback" required /></label>
      <button disabled={busy}>Save feedback</button>
    </form>
    <RequestError error={error} />
    {saved && <p role="status">Feedback saved to project memory.</p>}
  </section>;
}
