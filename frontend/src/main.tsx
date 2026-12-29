import React, { useCallback, useEffect, useState, useRef } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import { ProtectedRoute, authorizedFetch } from "./auth";
import { Delivery, Incidents } from "./delivery";
import { DocumentVersions, Exports, ExtractRequirements, Feedback, RequirementDetails, Search, SourceInspection } from "./knowledge";
import type { RequirementDetailsData } from "./knowledge";
type Artifact = { id: string; [key: string]: unknown };
type Task = { id: string; title: string; description: string; requirement_ids: string[] };
type RunSummary = { run_id: string; query: string; created?: number; requirements_only?: boolean };
type Job = {
  id: string;
  kind?: string;
  status: string;
  stage: string;
  progress: number;
  error?: string;
  run_id?: string;
  document?: string;
  doc_type?: string;
  events?: { stage: string; status: string; at: number; elapsed_seconds?: number }[];
  failed_stage?: string;
  elapsed_seconds?: number;
  started_at?: number;
  created?: number;
  client_started_at?: number;
};
type DocumentInfo = {
  doc_type?: string;
  version?: number;
  [key: string]: unknown;
};
type Project = {
  id: string;
  name: string;
  settings: { integration_mode: string };
};
type State = {
  run: Omit<RequirementDetailsData, "requirements"> & {
    run_id: string;
    requirements: Artifact[];
    stories: Artifact[];
    test_cases: Artifact[];
    requirement_coverage: { requirements_without_stories?: string[] };
    coverage: { percent: number };
    [key: string]: unknown;
  };
  revision: number;
  requirements_only?: boolean;
  tasks?: Task[];
  extraction?: { analysis_performed: boolean };
  approvals: Record<string, { action: string; version: number }>;
  versions: Record<string, number>;
  history: unknown[];
  publications: Record<string, unknown>[];
  semantic_review: Record<string, unknown>;
  metrics: unknown;
};
const tabs = [
  "Documents",
  "Requirements",
  "Stories",
  "Tests",
  "Approvals",
  "Delivery",
  "Integrations",
  "Incidents",
  "History",
  "Exports",
  "Settings",
] as const;
type Tab = typeof tabs[number];
const workflowJobViews: Partial<Record<string, { tab: Tab; label: string }>> = {
  extraction: { tab: "Requirements", label: "Requirement extraction" },
  analysis: { tab: "Requirements", label: "Requirement analysis" },
  story: { tab: "Stories", label: "Story drafting" },
  story_tests: { tab: "Tests", label: "Test case generation" },
};
const fullWorkflowJobView = { tab: "History", label: "Workflow generation" } as const;
const tabGroups: { heading?: string; tabs: readonly Tab[] }[] = [
  { tabs: ["Documents", "Requirements", "Stories", "Tests", "Approvals"] },
  { heading: "Delivery", tabs: ["Delivery", "Integrations", "Incidents"] },
  { heading: "Project Management", tabs: ["History", "Exports", "Settings"] },
];
const tabLabels: Record<Tab, string> = {
  Documents: "Documents",
  Requirements: "Requirements",
  Stories: "Stories & Tasks",
  Tests: "Test Cases",
  Approvals: "Approvals",
  Integrations: "Integrations",
  History: "History",
  Exports: "Exports",
  Settings: "Settings",
  Delivery: "Delivery",
  Incidents: "Incidents",
};
const tabIcons: Record<Tab, string> = {
  Documents: "M6 3h8l4 4v14H6z M14 3v5h4 M9 12h6 M9 16h6",
  Requirements: "M4 6h3 M10 6h10 M4 12h3 M10 12h10 M4 18h3 M10 18h10",
  Stories: "M12 6a6 6 0 0 0-5-2H3v14h4a6 6 0 0 1 5 2 6 6 0 0 1 5-2h4V4h-4a6 6 0 0 0-5 2z M12 6v14",
  Tests: "M9 3h6 M10 3v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3 M7 14h10",
  Approvals: "M3 12l5 5L21 4 M21 12v7a2 2 0 0 1-2 2H5",
  Integrations: "M9 3v5 M15 3v5 M7 8h10v3a5 5 0 0 1-10 0z M12 16v5",
  History: "M3 12a9 9 0 1 1 3 7 M3 6v6h6 M12 7v5l3 2",
  Exports: "M12 3v12m-4-4 4 4 4-4 M4 15v5h16v-5",
  Settings: "M4 6h5m4 0h7 M4 12h10m4 0h2 M4 18h3m4 0h9 M9 4v4m5 2v4m-7 2v4",
  Delivery: "M3 7l9-4 9 4v10l-9 4-9-4z M3 7l9 4 9-4 M12 11v10 M7 5l10 4",
  Incidents: "M12 3 2 20h20z M12 9v5 M12 17h.01",
};
const sidebarMin = 200;
const sidebarMax = 400;
const sidebarDefault = 260;
const clampSidebarWidth = (width: number) => Math.min(sidebarMax, Math.max(sidebarMin, width));
const artifactKinds = ["requirements", "stories", "test_cases"] as const;
type ArtifactKind = typeof artifactKinds[number];
const artifactTab: Partial<Record<Tab, ArtifactKind>> = {
  Requirements: "requirements",
  Stories: "stories",
  Tests: "test_cases",
};

function artifactStatus(snapshot: State, kind: ArtifactKind, id: string) {
  const key = `${kind}:${id}`;
  const approval = snapshot.approvals[key];
  return approval && approval.version === snapshot.versions[key] ? approval.action : "draft";
}

const isActive = (job: Job) => job.status === "queued" || job.status === "running";

async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const response = await authorizedFetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const text = await response.text();
    let detail: unknown = text;
    try {
      detail = (JSON.parse(text) as { detail?: unknown }).detail ?? text;
    } catch {
      // Keep plain-text API errors readable.
    }
    if (response.status === 404 && detail === "Not Found" && method === "POST") {
      throw Error("This action is unavailable on the running backend. Restart the backend and refresh this page.");
    }
    throw Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return response.json();
}

async function uploadApi<T>(path: string, body: FormData): Promise<T> {
  const response = await authorizedFetch(path, { method: "POST", body });
  if (!response.ok) {
    if (response.status === 401) throw Error("Session expired.");
    const text = await response.text();
    let detail: unknown = text;
    try {
      detail = (JSON.parse(text) as { detail?: unknown }).detail ?? text;
    } catch {
      // Keep plain-text API errors readable.
    }
    throw Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return response.json();
}

const ingestionStages = [
  ["uploading", "Uploading document"],
  ["parsing", "Reading document"],
  ["chunking", "Splitting into passages"],
  ["embedding_generation", "Analyzing passages"],
  ["vector_indexing", "Preparing meaning-based search"],
  ["bm25_indexing", "Preparing keyword search"],
  ["completed", "Ready to search"],
] as const;

function stageLabel(stage: string) {
  return ingestionStages.find(([key]) => key === stage)?.[1] ?? stage;
}

function elapsedLabel(job: Job, now: number) {
  const started = job.client_started_at ?? job.started_at ?? job.created;
  const elapsed = (job.status === "completed" || job.status === "failed")
    && job.elapsed_seconds !== undefined
    ? job.elapsed_seconds
    : started ? Math.max(0, now / 1000 - started) : 0;
  return `${elapsed.toFixed(1)}s`;
}
function HeaderActions({ theme, toggleTheme, username, logout }: {
  theme: "dark" | "light";
  toggleTheme: () => void;
  username: string;
  logout: () => void;
}) {
  const [profileOpen, setProfileOpen] = useState(false);
  const profile = useRef<HTMLDivElement>(null);
  const profileButton = useRef<HTMLButtonElement>(null);
  const themeLabel = theme === "dark" ? "Switch to light theme" : "Switch to dark theme";

  useEffect(() => {
    if (!profileOpen) return;
    function closeOutside(event: PointerEvent) {
      if (event.target instanceof Node && !profile.current?.contains(event.target)) {
        setProfileOpen(false);
      }
    }
    function closeWithEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setProfileOpen(false);
      profileButton.current?.focus();
    }
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeWithEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeWithEscape);
    };
  }, [profileOpen]);

  return (
    <div className="account-actions">
      <button type="button" className="header-icon theme-toggle" aria-label={themeLabel}
        data-tooltip={themeLabel} onClick={toggleTheme}>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          {theme === "dark"
            ? <path d="M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19" />
            : <path d="M20.8 14.1A9 9 0 0 1 9.9 3.2 9 9 0 1 0 20.8 14.1Z" />}
        </svg>
      </button>
      <div className="profile-control" ref={profile}>
        <button type="button" className="header-icon profile-toggle" aria-label="Account"
          aria-expanded={profileOpen} aria-controls="workbench-account" ref={profileButton}
          onClick={() => setProfileOpen((open) => !open)}>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M15.5 8a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z M5 20v-1a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v1" />
          </svg>
        </button>
        <div className="profile-dropdown" id="workbench-account" hidden={!profileOpen}>
          <div className="profile-username">{username}</div>
          <button type="button" className="sign-out" onClick={logout}>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5M10 12h11m-5-5 5 5-5 5" />
            </svg>
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}

function App({ username, logout }: { username: string; logout: () => void }) {
  const [theme, setTheme] = useState<"dark" | "light">(
    () => (localStorage.getItem("sdlc-theme") === "light" ? "light" : "dark"),
  );
  const [sidebarWidth, setSidebarWidth] = useState(() => {
    const stored = localStorage.getItem("sdlc-sidebar-width");
    const width = Number(stored);
    return stored && Number.isFinite(width) ? clampSidebarWidth(width) : sidebarDefault;
  });
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem("sdlc-sidebar-collapsed") === "true",
  );
  const [resizing, setResizing] = useState(false);
  const drag = useRef<{ pointerId: number; startX: number; startWidth: number } | null>(null);
  useEffect(() => {
    if (!resizing) localStorage.setItem("sdlc-sidebar-width", String(sidebarWidth));
  }, [sidebarWidth, resizing]);
  useEffect(() => {
    localStorage.setItem("sdlc-sidebar-collapsed", String(sidebarCollapsed));
  }, [sidebarCollapsed]);
  const [projects, setProjects] = useState<Project[]>([]),
    [project, setProject] = useState(""),
    [name, setName] = useState(""),
    [tab, setTab] = useState<Tab>(() => {
      const saved = localStorage.getItem("sdlc-tab");
      return tabs.find((item) => item === saved) ?? "Documents";
    });
  const [runs, setRuns] = useState<RunSummary[]>([]),
    [runId, setRunId] = useState(""),
    [state, setState] = useState<State | null>(null);
  const [documents, setDocuments] = useState<Record<string, DocumentInfo>>({}),
    [jobs, setJobs] = useState<Job[]>([]);
  const [pendingUploads, setPendingUploads] = useState<Job[]>([]);
  const [clock, setClock] = useState(Date.now());
  const [error, setError] = useState(""),
    [actor, setActor] = useState("Reviewer"),
    [comment, setComment] = useState(""),
    [busy, setBusy] = useState(false),
    [uploading, setUploading] = useState(false);
  const [editing, setEditing] = useState<Artifact | null>(null),
    [impact, setImpact] = useState<{ extraction_stale?: boolean; requirement_ids?: string[] } | null>(null),
    [mode, setMode] = useState("mock");
  const [pickedRequirements, setPickedRequirements] = useState<string[]>([]);
  const [taskDraft, setTaskDraft] = useState<{ title: string; description: string; revision: number } | null>(null);
  const [taskActivity, setTaskActivity] = useState<{ runBase: string; label: string } | null>(null);
  const addingTask = taskDraft !== null;
  const context = useRef({ project: "", run: "" });
  const snapshotRequest = useRef(0);
  const settingsDirty = useRef(false);
  const submittedJob = useRef<string | null>(null);
  const [editRevision, setEditRevision] = useState(0);
  const base = "/projects/" + project,
    runBase = base + "/runs/" + runId;
  const kind = artifactTab[tab] ?? "stories";
  const selectedProject = projects.find((item) => item.id === project);
  const hasDocuments = Object.keys(documents).length > 0;
  const extractionStale = impact?.extraction_stale === true;
  const workflowJobActive = jobs.some((job) => job.kind !== "ingestion" && isActive(job));
  const pollingIds = jobs.filter(isActive).map((job) => job.id).sort().join(",");
  const ingestionActive = [...pendingUploads, ...jobs].some((job) => job.kind === "ingestion" && isActive(job));
  const needsManualReview = state?.semantic_review.method === "review_incomplete";
  const uncoveredIds = new Set(state?.requirements_only ? [] : state?.run.requirement_coverage?.requirements_without_stories);
  const requirements = state?.run.requirements ?? [];
  const requirementNumbers = new Map(requirements.map(({ id }, index) => [id, index + 1]));
  const uncoveredRequirements = requirements.filter((requirement) => uncoveredIds.has(requirement.id));
  const staleRequirementIds = new Set(impact?.requirement_ids);
  const selectedRequirements = requirements.map(({ id }) => id).filter((id) => pickedRequirements.includes(id)
    && !staleRequirementIds.has(id) && state && artifactStatus(state, "requirements", id) === "approved");
  const tasks = state?.tasks ?? [];
  const canCreateWork = !busy && !workflowJobActive && !extractionStale && !editing && selectedRequirements.length > 0;
  const taskSelectionChanged = taskDraft !== null
    && (selectedRequirements.length !== pickedRequirements.length || taskDraft.revision !== state?.revision);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("sdlc-theme", theme);
  }, [theme]);
  useEffect(() => { localStorage.setItem("sdlc-tab", tab); }, [tab]);
  useEffect(() => {
    setPickedRequirements([]);
    setTaskDraft(null);
  }, [runBase]);
  useEffect(() => {
    if (!ingestionActive) return;
    setClock(Date.now());
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [ingestionActive]);
  const selectRun = useCallback((id: string) => {
    const currentProject = context.current.project;
    context.current = { project: currentProject, run: id };
    if (currentProject) localStorage.setItem("sdlc-run-" + currentProject, id);
    setRunId(id);
    setState(null);
    setImpact(null);
    setEditing(null);
  }, []);
  const loadSnapshot = useCallback(async (id: string) => {
    const selection = context.current;
    const request = ++snapshotRequest.current;
    const path = base + "/runs/" + id;
    const [snapshot, changes] = await Promise.all([api<State>(path), api<NonNullable<typeof impact>>(path + "/impact")]);
    if (context.current !== selection || snapshotRequest.current !== request) return;
    setState(snapshot);
    setImpact(changes);
  }, [base]);
  const refresh = useCallback(async (polledJobs?: Job[]) => {
    if (!project) return;
    const [nextDocuments, nextRuns, nextJobs, settings] = await Promise.all([
      api<Record<string, DocumentInfo>>(base + "/documents"),
      api<RunSummary[]>(base + "/runs"),
      polledJobs ?? api<Job[]>(base + "/jobs"),
      api<Project>(base + "/settings"),
    ]);
    if (context.current.project !== project) return;
    setDocuments(nextDocuments);
    setRuns(nextRuns);
    setJobs(nextJobs);
    if (!settingsDirty.current) setMode(settings.settings.integration_mode);
    const submitted = nextJobs.find((job) => job.id === submittedJob.current && !isActive(job));
    if (submitted) {
      submittedJob.current = null;
      sessionStorage.removeItem("sdlc-job-" + project);
    }
    const current = context.current.run;
    const stored = localStorage.getItem("sdlc-run-" + project);
    const existing = (id: string | null) => nextRuns.some((item) => item.run_id === id) ? id : undefined;
    const id = (submitted?.status === "completed" && submitted.run_id) ||
      existing(current) || existing(stored) || nextRuns.at(-1)?.run_id;
    if (id && id !== current) selectRun(id);
    else if (id) await loadSnapshot(id);
  }, [base, project, selectRun, loadSnapshot]);
  async function action(fn: () => Promise<unknown>, refreshAfter = true) {
    setError("");
    setBusy(true);
    try {
      await fn();
      if (refreshAfter) await refresh();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    api<Project[]>("/projects")
      .then((items) => {
        setProjects(items);
        const saved = localStorage.getItem("sdlc-project");
        if (saved && items.some((item) => item.id === saved) && !context.current.project) selectProject(saved);
      })
      .catch((e) => setError(String(e)));
  }, []);
  useEffect(() => {
    void refresh().catch((e) => {
      if (context.current.project === project) setError(String(e));
    });
  }, [project, refresh]);
  useEffect(() => {
    if (!runId) return;
    const selection = context.current;
    void loadSnapshot(runId).catch((e) => {
      if (context.current === selection) setError(String(e));
    });
  }, [runId, loadSnapshot]);
  useEffect(() => {
    if (!project || !pollingIds || uploading) return;
    const activeIds = new Set(pollingIds.split(","));
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const latest = await api<Job[]>(base + "/jobs");
        if (stopped) return;
        if (latest.some((job) => activeIds.has(job.id) && !isActive(job))) {
          await refresh(latest);
        } else {
          setJobs(latest);
          timer = setTimeout(poll, 1500);
        }
      } catch (e) {
        if (!stopped) setError(String(e));
      }
    }
    timer = setTimeout(poll, 1500);
    return () => { stopped = true; clearTimeout(timer); };
  }, [base, project, pollingIds, refresh, uploading]);
  function selectProject(id: string) {
    context.current = { project: id, run: "" };
    if (id) localStorage.setItem("sdlc-project", id);
    else localStorage.removeItem("sdlc-project");
    settingsDirty.current = false;
    submittedJob.current = id ? sessionStorage.getItem("sdlc-job-" + id) : null;
    setProject(id);
    setRunId("");
    setRuns([]);
    setDocuments({});
    setJobs([]);
    setPendingUploads([]);
    setState(null);
    setEditing(null);
    setImpact(null);
  }
  async function create() {
    await action(async () => {
      const p = await api<Project>("/projects", "POST", { name });
      setProjects(await api<Project[]>("/projects"));
      selectProject(p.id);
    }, false);
  }
  function submitJob(path: string, body: Record<string, unknown>, onQueued?: () => void) {
    void action(async () => {
      const job = await api<Job>(path, "POST", body);
      submittedJob.current = job.id;
      sessionStorage.setItem("sdlc-job-" + project, job.id);
      setJobs((items) => [job, ...items.filter((item) => item.id !== job.id)]);
      onQueued?.();
    });
  }
  function draftTask(revision: number) {
    const current = context.current;
    setTaskActivity({ runBase, label: "Drafting task" });
    setTab("Stories");
    void action(async () => {
      const draft = await api<{ title: string; description: string }>(runBase + "/tasks/draft", "POST", {
        revision, requirement_ids: selectedRequirements,
      });
      if (context.current !== current) return;
      setPickedRequirements(selectedRequirements);
      setTaskDraft({ ...draft, revision });
    }, false).finally(() => setTaskActivity(null));
  }
  async function deleteProject() {
    if (!selectedProject || busy) return;
    if (!window.confirm(
      `Permanently delete "${selectedProject.name}"? Its local documents, runs, approvals, and feedback will be removed.`,
    )) return;
    await action(async () => {
      await api("/projects/" + encodeURIComponent(selectedProject.id), "DELETE");
      setProjects((items) => items.filter((item) => item.id !== selectedProject.id));
      selectProject("");
      setError("");
    }, false);
  }
  async function decide(kind: ArtifactKind, artifact: Artifact, decision: "approved" | "rejected") {
    await action(() =>
      api(runBase + "/decisions", "POST", {
        kind,
        artifact_id: artifact.id,
        decision,
        revision: state!.revision,
        actor,
        comment,
      }),
    );
  }
  async function upload(form: HTMLFormElement) {
    const options = new FormData(form);
    const files = options.getAll("files").filter((item): item is File => item instanceof File && !!item.name);
    if (!files.length) return;
    setError("");
    setBusy(true);
    setUploading(true);
    const failed: string[] = [];
    async function waitForIngestionJob(id: string) {
      while (true) {
        const latestJobs = await api<Job[]>(base + "/jobs");
        const latest = latestJobs.find((job) => job.id === id);
        if (!latest) throw Error("The ingestion job disappeared before it finished.");
        setJobs((items) => [latest, ...items.filter((item) => item.id !== id)]);
        if (latest.status === "completed" || latest.status === "failed") return latest;
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }
    try {
      for (const file of files) {
        const localId = `upload-${Date.now()}-${Math.random().toString(16).slice(2)}`;
        const localJob: Job = {
          id: localId,
          kind: "ingestion",
          status: "running",
          stage: "uploading",
          progress: 0,
          document: file.name,
          doc_type: String(options.get("doc_type")),
          client_started_at: Date.now() / 1000,
          events: [{ stage: "uploading", status: "running", at: Date.now() / 1000 }],
        };
        setPendingUploads((items) => [...items, localJob]);
        const body = new FormData();
        body.set("file", file);
        body.set("doc_type", String(options.get("doc_type")));
        const ocr = options.get("ocr");
        if (ocr) body.set("ocr", String(ocr));
        try {
          const job = await uploadApi<Job>(base + "/documents/jobs", body);
          setPendingUploads((items) => items.filter((item) => item.id !== localId));
          setJobs((items) => [job, ...items.filter((item) => item.id !== job.id)]);
          const finished = await waitForIngestionJob(job.id);
          if (finished.status === "failed") {
            failed.push(`${file.name}: ${finished.error ?? "Document ingestion failed."}`);
          }
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error);
          setPendingUploads((items) => items.map((item) => item.id === localId
            ? {
              ...item,
              status: "failed",
              stage: "failed",
              failed_stage: "uploading",
              error: message,
              events: item.events?.map((event) => ({ ...event, status: "failed" })),
            }
            : item));
          failed.push(`${file.name}: ${message}`);
          if (message === "Session expired.") break;
        }
      }
      try {
        await refresh();
      } catch (error) {
        failed.push(String(error));
      }
    } finally {
      setUploading(false);
      setBusy(false);
    }
    setError(failed.join("\n"));
    const input = form.elements.namedItem("files");
    if (input instanceof HTMLInputElement) input.value = "";
  }
  const ingestionJobs = [...pendingUploads, ...jobs.filter((job) => job.kind === "ingestion")];
  const activeOrFailedIngestions = ingestionJobs.filter((job) =>
    ["running", "queued", "failed", "interrupted"].includes(job.status),
  );
  function artifacts(kind: ArtifactKind) {
    return state?.run[kind] ?? [];
  }
  const editor = editing && (
    <section className="editor">
      {kind === "requirements" ? <h3>Edit requirement</h3> : <h2>Edit artifact</h2>}
      <p>
        {state?.requirements_only
          ? "Saving an edited requirement clears its approval and analysis findings."
          : kind === "requirements"
            ? "Saving clears workflow approvals and semantic review."
            : "Saving clears approvals and semantic review. Changing criteria removes stale tests."}
      </p>
      {typeof editing.category === "string" && <label>
        Category
        <select value={editing.category}
          onChange={(event) => setEditing({ ...editing, category: event.target.value })}>
          <option value="functional">Functional</option>
          <option value="non_functional">Non-functional</option>
          <option value="business_rule">Business rule</option>
          <option value="constraint">Constraint</option>
        </select>
      </label>}
      {Object.entries(editing)
        .filter(
          ([key, value]) =>
            [
              "text",
              "title",
              "as_a",
              "i_want",
              "so_that",
              "preconditions",
              "expected",
              "acceptance_criteria",
              "steps",
            ].includes(key) &&
            (typeof value === "string" || Array.isArray(value)),
        )
        .map(([key, value]) => (
          <label key={key}>
            {key === "text" ? "Requirement text" : key.replaceAll("_", " ")}
            <textarea
              autoFocus={kind === "requirements" && key === "text"}
              value={
                Array.isArray(value)
                  ? value.join("\n")
                  : String(value)
              }
              onChange={(e) =>
                setEditing({
                  ...editing,
                  [key]: Array.isArray(value)
                    ? e.target.value.split("\n").filter(Boolean)
                    : e.target.value,
                })
              }
            />
          </label>
        ))}
      <button
        disabled={busy}
        onClick={() =>
          void action(async () => {
            await api(
              runBase + "/artifacts/" + kind + "/" + editing.id,
              "PUT",
              {
                payload: editing,
                revision: editRevision,
                actor,
                comment,
              },
            );
            setEditing(null);
          })
        }
      >
        Save draft
      </button>
      <button onClick={() => setEditing(null)}>Cancel</button>
    </section>
  );
  return (
    <div className="shell" data-sidebar-collapsed={sidebarCollapsed} data-sidebar-resizing={resizing}
      style={{ "--sidebar-width": `${sidebarWidth}px` } as React.CSSProperties}>
      <aside id="workbench-sidebar" aria-label="Workbench sidebar">
        <div className="sidebar-top">
          <div className="brand" hidden={sidebarCollapsed}>
            SDLC<span>Requirements to reviewed delivery</span>
          </div>
          <button type="button" className="sidebar-toggle" aria-expanded={!sidebarCollapsed}
            aria-controls="sidebar-controls" aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setSidebarCollapsed((collapsed) => !collapsed)}>
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4 5h16v14H4z M9 5v14" />
              <path d={sidebarCollapsed ? "m13 9 3 3-3 3" : "m16 9-3 3 3 3"} />
            </svg>
          </button>
        </div>
        <div className="sidebar-scroll">
          <div id="sidebar-controls" hidden={sidebarCollapsed}>
            <label>
              Project
              <select
                value={project}
                disabled={busy}
                onChange={(e) => selectProject(e.target.value)}
              >
                <option value="">Select project</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="project-delete" disabled={!selectedProject || busy}
              onClick={() => void deleteProject()}>
              Delete project
            </button>
            <div className="create">
              <input
                aria-label="New project name"
                placeholder="New project name"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <button disabled={!name.trim() || busy} onClick={() => void create()}>
                Create
              </button>
            </div>
          </div>
          <nav aria-label="Workbench navigation">
            {tabGroups.map((group) => (
              <div className="nav-group" key={group.heading ?? "main"}>
                {group.heading && !sidebarCollapsed && (
                  <div className="nav-group-heading">{group.heading}</div>
                )}
                {group.tabs.map((t) => (
                  <button
                    className={tab === t ? "active" : ""}
                    aria-current={tab === t ? "page" : undefined}
                    aria-label={tabLabels[t]}
                    title={sidebarCollapsed ? tabLabels[t] : undefined}
                    onClick={() => {
                      setEditing(null);
                      setTab(t);
                    }}
                    key={t}
                  >
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                      strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d={tabIcons[t]} />
                    </svg>
                    {!sidebarCollapsed && <span>{tabLabels[t]}</span>}
                  </button>
                ))}
              </div>
            ))}
          </nav>
          <small hidden={sidebarCollapsed}>Local JSON storage<br />Offline mock available</small>
        </div>
        {!sidebarCollapsed && <div className="sidebar-resize" role="separator" tabIndex={0}
          aria-label="Resize sidebar" aria-orientation="vertical" aria-controls="workbench-sidebar"
          aria-valuemin={sidebarMin} aria-valuemax={sidebarMax} aria-valuenow={sidebarWidth}
          onPointerDown={(event) => {
            if (event.button !== 0 || drag.current) return;
            event.currentTarget.setPointerCapture(event.pointerId);
            drag.current = { pointerId: event.pointerId, startX: event.clientX, startWidth: sidebarWidth };
            setResizing(true);
          }}
          onPointerMove={(event) => {
            const start = drag.current;
            if (start?.pointerId === event.pointerId) {
              setSidebarWidth(clampSidebarWidth(start.startWidth + event.clientX - start.startX));
            }
          }}
          onLostPointerCapture={(event) => {
            if (drag.current?.pointerId !== event.pointerId) return;
            drag.current = null;
            setResizing(false);
          }}
          onKeyDown={(event) => {
            if (event.key === "Home") setSidebarWidth(sidebarMin);
            else if (event.key === "End") setSidebarWidth(sidebarMax);
            else if (event.key === "ArrowLeft") setSidebarWidth((width) => clampSidebarWidth(width - 10));
            else if (event.key === "ArrowRight") setSidebarWidth((width) => clampSidebarWidth(width + 10));
            else return;
            event.preventDefault();
          }} />}
      </aside>
      <main>
        <header>
          <div>
            <p className="eyebrow">AI WORKBENCH</p>
            <h1>{tab}</h1>
          </div>
          <HeaderActions theme={theme} username={username} logout={logout}
            toggleTheme={() => setTheme((current) => current === "dark" ? "light" : "dark")} />
        </header>
        {error && (
          <div role="alert" className="error">
            {error}
          </div>
        )}
        {!project ? (
          <section>
            <h2>Start with a project</h2>
            <p>
              Create an isolated workspace, upload your requirements and
              generate a reviewable workflow.
            </p>
          </section>
        ) : (
          <>
            {needsManualReview && tab !== "Approvals" && (
              <section className="review-notice" role="status">
                <strong>Needs manual review</strong>
                <p>{typeof state?.semantic_review.warning === "string"
                  ? state.semantic_review.warning
                  : "The generated snapshot is available. Some criteria still need semantic review."}</p>
                <button type="button" onClick={() => { setEditing(null); setTab("Approvals"); }}>
                  Open quality review
                </button>
              </section>
            )}
            {jobs.map((job) => {
              if (job.kind === "ingestion" || !(isActive(job) || ["failed", "interrupted"].includes(job.status))) return null;
              const view = workflowJobViews[job.kind ?? ""] ?? fullWorkflowJobView;
              if (view.tab !== tab) return null;
              return <section key={job.id} aria-live="polite">
                <strong>{view.label} · {job.status}</strong>
                <p>{job.failed_stage ?? job.stage}</p>
                <progress aria-label={view.label} value={job.progress} max="100" />
                {job.error && <p>{job.error}</p>}
              </section>;
            })}
            {tab === "Stories" && taskActivity?.runBase === runBase && (
              <section role="status">
                <strong>{taskActivity.label}…</strong>
                <progress aria-label={taskActivity.label} />
              </section>
            )}
            {tab === "Documents" && (<>
              <section>
                <h2>Project knowledge base</h2>
                <p>
                  PDF, DOCX, Markdown, TXT and Excel. Uploading the same name
                  creates a new source version.
                </p>
                {activeOrFailedIngestions.map((job) => (
                  <article className={`ingestion-card ingestion-${job.status}`} key={job.id} aria-live="polite">
                    <div className="row">
                      <h3>{job.document}</h3>
                      <span className={`badge status-${job.status}`}>
                        {job.status === "running" ? "Processing" : job.status}
                      </span>
                    </div>
                    <p className="ingestion-current">
                      {job.status === "failed"
                        ? `Failed during ${stageLabel(job.failed_stage ?? job.stage)}`
                        : job.status === "queued"
                          ? "Queued for processing"
                          : stageLabel(job.stage)}
                      {job.status === "running" && <span className="ingestion-spinner" aria-label="Processing" />}
                    </p>
                    {job.stage === "uploading" && job.status === "running"
                      ? <progress className="indeterminate" max="100" aria-label="Uploading document" />
                      : <progress value={job.progress} max="100" aria-label="Ingestion stages completed" />}
                    <div className="ingestion-progress-label">
                      <span>{job.progress}% of stages complete</span>
                      <span>Elapsed {elapsedLabel(job, clock)}</span>
                    </div>
                    <ol className="ingestion-stages">
                      {ingestionStages.map(([stage, label]) => {
                        const event = job.events?.find((item) => item.stage === stage);
                        const state = event?.status
                          ?? (job.stage === stage && job.status === "running" ? "running" : "pending");
                        return <li className={`stage-${state}`} key={stage}>{label}</li>;
                      })}
                    </ol>
                    {job.error && <p className="ingestion-error" role="alert">{job.error}</p>}
                  </article>
                ))}
                <form className="knowledge-grid" onSubmit={(event) => {
                  event.preventDefault();
                  void upload(event.currentTarget);
                }}>
                  <label>Documents<input name="files" type="file" multiple required
                    accept=".pdf,.docx,.md,.txt,.xlsx,.xlsm" /></label>
                  <label>Document type<select name="doc_type">
                    <option>BRD</option><option>PRD</option><option>Test</option><option>Other</option>
                  </select></label>
                  <label>OCR for scanned PDFs<select name="ocr" defaultValue="false">
                    <option value="true">Enabled</option>
                    <option value="false">Disabled</option>
                  </select></label>
                  <button disabled={busy}>Upload documents</button>
                </form>
              </section>
              <Search key={base} api={api} base={base} names={Object.keys(documents)} />
              {Object.entries(documents).length > 0 && <section>
                <details className="document-tool">
                  <summary>Uploaded documents</summary>
                  {Object.entries(documents).map(([name, details]) => (
                    <article className="document-card" key={name}>
                      <div className="row">
                        <h3>{name}</h3>
                        <span className="badge status-approved">Ready to search</span>
                      </div>
                      <p className="document-meta">{details.doc_type}</p>
                      {(details.version ?? 1) > 1 && (
                        <DocumentVersions key={base + name + details.version} api={api} base={base} name={name} />
                      )}
                      <button
                        onClick={() =>
                          void action(() =>
                            api(
                              base + "/documents/" + encodeURIComponent(name),
                              "DELETE",
                            ),
                          )
                        }
                      >
                        {(details.version ?? 1) > 1 ? "Delete document and versions" : "Delete document"}
                      </button>
                    </article>
                  ))}
                </details>
              </section>}
            </>)}
            {tab === "Requirements" && (
              <section>
                {extractionStale && <p className="error" role="status">
                  Source versions or extraction scope changed. Extract into a new snapshot to continue.
                </p>}
                <ExtractRequirements key={base} names={Object.keys(documents)}
                  disabled={busy || workflowJobActive || !hasDocuments} reextract={!!state}
                  submit={(body) => submitJob(base + "/requirements/jobs", body)} />
                {!hasDocuments && <small>Upload a source document in Documents to start.</small>}
                {state && <RequirementDetails report={state.run} analyzed={state.extraction?.analysis_performed ?? true}
                  requirementNumbers={requirementNumbers} />}
                {state?.requirements_only && !state.extraction?.analysis_performed && (
                  <button type="button" disabled={busy || workflowJobActive || extractionStale || !state.run.requirements.length}
                    onClick={() => submitJob(runBase + "/requirements/analysis/jobs", { revision: state.revision })}>
                    Analyze requirements
                  </button>
                )}
              </section>
            )}
            {tab === "Requirements" && uncoveredRequirements.length > 0 && (
              <section className="review-notice">
                <h2>{uncoveredRequirements.length} requirements without a story</h2>
                <details>
                  <summary>View uncovered requirements</summary>
                  <ul>{uncoveredRequirements.map((requirement) => (
                    <li key={requirement.id}><strong>Requirement {requirementNumbers.get(requirement.id)}</strong> {String(requirement.text)}</li>
                  ))}</ul>
                </details>
              </section>
            )}
            {!state && tab !== "Requirements" && (artifactTab[tab] || ["Approvals", "Integrations", "Exports"].includes(tab)) && (
              <section>
                Generate a workflow to review requirements, stories and tests.
              </section>
            )}
            {state && tab === "Requirements" && requirements.length > 0 && (
              <section className="requirement-selection">
                <div className="row">
                  <strong>{selectedRequirements.length
                    ? `${selectedRequirements.length} selected`
                    : "Approve and select requirements that belong together"}</strong>
                  <div className="knowledge-buttons">
                    <button type="button" className="primary" disabled={!canCreateWork || addingTask}
                      onClick={() => submitJob(runBase + "/stories/jobs", {
                        revision: state.revision, requirement_ids: selectedRequirements,
                      }, () => {
                        setPickedRequirements([]);
                        setTab("Stories");
                      })}>Add story</button>
                    <button type="button" disabled={addingTask ? busy : !canCreateWork}
                      onClick={() => addingTask ? setTab("Stories") : draftTask(state.revision)}>
                      {addingTask ? "Open task draft" : "Add task"}
                    </button>
                  </div>
                </div>
              </section>
            )}
            {state && tab === "Stories" && taskDraft && (
              <section>
                <h2>Task draft</h2>
                {taskSelectionChanged && <p role="status">Requirements or approvals changed. Cancel this draft and create a new one.</p>}
                <form onSubmit={(event) => {
                  event.preventDefault();
                  if (!canCreateWork || taskSelectionChanged) return;
                  const form = new FormData(event.currentTarget);
                  const current = context.current;
                  setTaskActivity({ runBase, label: "Saving task" });
                  void action(async () => {
                    await api(runBase + "/tasks", "POST", {
                      revision: taskDraft.revision, requirement_ids: selectedRequirements,
                      title: form.get("title"), description: form.get("description"),
                    });
                    if (context.current === current) {
                      setPickedRequirements([]);
                      setTaskDraft(null);
                    }
                  }).finally(() => setTaskActivity(null));
                }}>
                  <label>Task title<input name="title" defaultValue={taskDraft.title} required maxLength={200} /></label>
                  <label>What needs to be done?<textarea name="description" defaultValue={taskDraft.description} rows={5} required maxLength={4000} /></label>
                  <div className="actions">
                    <button type="submit" className="primary" disabled={!canCreateWork || taskSelectionChanged}>Save task</button>
                    <button type="button" disabled={busy} onClick={() => { setTaskDraft(null); setTab("Requirements"); }}>Cancel task</button>
                  </div>
                </form>
              </section>
            )}
            {state && artifactTab[tab] && (
              <>
                {kind === "requirements" && <h2>{requirements.length} {requirements.length === 1 ? "requirement" : "requirements"}</h2>}
                {kind === "test_cases" && <div className="stats">
                  <span>Snapshot revision {state.revision}</span>
                  {!state.requirements_only && <span>
                    Mapped criterion coverage {state.run.coverage.percent}%
                  </span>}
                  <span>{artifacts(kind).length} artifacts</span>
                </div>}
                {artifacts(kind).map((a) => {
                  const number = kind === "requirements" ? requirementNumbers.get(a.id) : undefined;
                  const status = extractionStale && kind === "requirements" ? "stale" : artifactStatus(state, kind, a.id);
                  return (
                    <article key={a.id} id={number == null ? undefined : `requirement-${number}`}>
                      <div className="row">
                        <h3>{String(a.title || a.text)}</h3>
                        <span className={`badge status-${status}`}>
                          {status}
                        </span>
                        {kind === "requirements" && tasks.some((task) => task.requirement_ids.includes(a.id))
                          && <span className="badge">Task linked</span>}
                      </div>
                      <small>
                        {number == null ? `${a.id} · Version ${state.versions[kind + ":" + a.id]}` : `Requirement ${number}`}
                        {typeof a.category === "string" && ` · ${a.category.replaceAll("_", " ")}`}
                      </small>
                      {kind === "stories" && Array.isArray(a.requirement_ids) && (
                        <p>{(a.requirement_ids as string[]).map((id) => requirementNumbers.get(id))
                          .filter((number) => number != null).map((number) => `Requirement ${number}`).join(" · ")}</p>
                      )}
                      {a.i_want !== undefined && (
                        <p>
                          As a {String(a.as_a)}, I want {String(a.i_want)}, so
                          that {String(a.so_that)}.
                        </p>
                      )}
                      {["acceptance_criteria", "steps"].map(
                        (field) =>
                          Array.isArray(a[field]) && (
                            <ol key={field}>
                              {(a[field] as string[]).map((text, i) => (
                                <li key={i}>{text}</li>
                              ))}
                            </ol>
                          ),
                      )}
                      {a.expected !== undefined && (
                        <p>Expected: {String(a.expected)}</p>
                      )}
                      <details>
                        <summary>{kind === "requirements" ? "Source evidence" : "Traceability and supporting evidence"}</summary>
                        {kind !== "requirements" && <pre>
                          {JSON.stringify(
                            {
                              sources: a.sources,
                              requirements: a.requirement_ids,
                              criteria: a.criterion_ids,
                            },
                            null,
                            2,
                          )}
                        </pre>}
                        {Array.isArray(a.sources) && a.sources.map((source, index) => {
                          const chunkId = typeof source === "string" ? source : source?.chunk_id;
                          return typeof chunkId === "string" && <div key={base + chunkId + ":" + index}>
                            {typeof source?.evidence === "string" && <blockquote>{source.evidence}</blockquote>}
                            <SourceInspection api={api} base={base} chunkId={chunkId}
                              label={kind === "requirements" ? (source?.doc ?? "View source") : undefined} />
                          </div>;
                        })}
                      </details>
                      <div className="actions">
                        {kind === "requirements" && <label className="knowledge-checkbox">
                          <input type="checkbox" checked={selectedRequirements.includes(a.id)}
                            disabled={busy || workflowJobActive || addingTask || extractionStale || staleRequirementIds.has(a.id) || status !== "approved"}
                            onChange={(event) => {
                              const selected = event.currentTarget.checked;
                              setPickedRequirements((ids) => selected ? [...ids, a.id] : ids.filter((id) => id !== a.id));
                            }} />
                          {status === "approved" ? "Select for story or task" : "Approve to select"}
                        </label>}
                        <button
                          disabled={busy || editing?.id === a.id}
                          onClick={() => {
                            setEditRevision(state.revision);
                            setEditing({ ...a });
                          }}
                        >
                          Edit
                        </button>
                        <button
                          disabled={busy || (extractionStale && kind === "requirements")}
                          onClick={() => void decide(kind, a, "approved")}
                        >
                          Approve
                        </button>
                        <button
                          onClick={() => void decide(kind, a, "rejected")}
                        >
                          Reject
                        </button>
                        {kind === "stories" && !state.run.test_cases.some((test) => test.story_id === a.id) && (
                          <button type="button" disabled={busy || workflowJobActive || status !== "approved" || !!editing}
                            title={status === "approved" ? undefined : "Approve this story before generating tests"}
                            onClick={() => submitJob(runBase + "/stories/" + encodeURIComponent(a.id) + "/tests/jobs",
                              { revision: state.revision }, () => setTab("Tests"))}>
                            Generate tests
                          </button>
                        )}
                        {(kind === "test_cases" || (kind === "stories" && state.run.test_cases.some((test) => test.story_id === a.id))) && <button
                          onClick={() =>
                            void action(() =>
                              api(runBase + "/regenerate", "POST", {
                                requirement_ids: [],
                                story_ids: kind === "stories" ? [a.id] : [],
                                test_case_ids:
                                  kind === "test_cases" ? [a.id] : [],
                                actor,
                              }),
                            )
                          }
                        >
                          Regenerate selected artifact
                        </button>}
                      </div>
                      {kind === "requirements" && editing?.id === a.id && editor}
                    </article>
                  );
                })}
              </>
            )}
            {kind !== "requirements" && editor}
            {tab === "Stories" && tasks.length > 0 && (
              <section>
                <h2>Tasks</h2>
                {tasks.map((task) => (
                  <article key={task.id}>
                    <h3>{task.title}</h3>
                    <p className="task-description">{task.description}</p>
                    <small>{task.requirement_ids.map((id) => requirementNumbers.get(id))
                      .filter((number) => number != null).map((number) => `Requirement ${number}`).join(" · ")}</small>
                  </article>
                ))}
              </section>
            )}
            {state && tab === "Approvals" && (
              <section>
                <details open={needsManualReview || undefined}>
                  <summary>AI quality review</summary>
                  <p>
                    Mock mode marks semantic entailment as unverified. Real
                    model judgments still require human review.
                  </p>
                  {needsManualReview && <p className="review-notice" role="status">
                    <strong>Needs manual review.</strong> Inspect the saved artifacts or retry AI review.
                  </p>}
                  <button
                    disabled={busy}
                    onClick={() =>
                      void action(() => api(runBase + "/review", "POST"))
                    }
                  >
                    {needsManualReview ? "Retry AI review" : "Review current snapshot"}
                  </button>
                  <pre>{JSON.stringify(state.semantic_review, null, 2)}</pre>
                </details>
                {(extractionStale || staleRequirementIds.size > 0) && (
                  <details>
                    <summary>Source change impact</summary>
                    <pre>{JSON.stringify(impact, null, 2)}</pre>
                  </details>
                )}
              </section>
            )}
            {state && tab === "Approvals" && (
              <section>
                <h2>Review queue</h2>
                <label>
                  Reviewer
                  <input
                    value={actor}
                    onChange={(e) => setActor(e.target.value)}
                  />
                </label>
                <label>
                  Review note
                  <textarea
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                  />
                </label>
                {artifactKinds.flatMap((k) =>
                  artifacts(k).map((a) => {
                    const status = extractionStale && k === "requirements" ? "stale" : artifactStatus(state, k, a.id);
                    return (
                      <article key={k + a.id}>
                        <strong>
                          {k}: {String(a.title || a.text)}
                        </strong>
                        <p className={`status-text status-${status}`}>
                          {status}
                        </p>
                        <button disabled={busy || (extractionStale && k === "requirements")}
                          onClick={() => void decide(k, a, "approved")}>
                          Approve current version
                        </button>
                        <button onClick={() => void decide(k, a, "rejected")}>
                          Reject
                        </button>
                      </article>
                    );
                  }),
                )}
              </section>
            )}
            {state && tab === "Integrations" && (
              <section>
                <h2>Publish approved artifacts</h2>
                <p>
                  Mode: {mode}. Upstream requirements and stories must also be
                  approved. Credentials remain on the backend.
                </p>
                {["jira", "testrail"].map((target) => (
                  <button
                    key={target}
                    disabled={busy}
                    onClick={() =>
                      void action(() =>
                        api(runBase + "/publish", "POST", { target }),
                      )
                    }
                  >
                    Publish to {target}
                  </button>
                ))}
                {state.publications.map((p, i) => (
                  <article key={i}>
                    <pre>{JSON.stringify(p, null, 2)}</pre>
                    {p.status !== "published" && p.status !== "failed" && (
                      <button
                        onClick={() => {
                          const external_id = window.prompt(
                            "Verified remote ID, or ABSENT after checking the remote system",
                          );
                          if (external_id)
                            void action(() =>
                              api(runBase + "/publications/reconcile", "POST", {
                                key: p.key,
                                actor,
                                ...(external_id === "ABSENT"
                                  ? { confirmed_absent: true }
                                  : { external_id }),
                              }),
                            );
                        }}
                      >
                        Reconcile outcome
                      </button>
                    )}
                  </article>
                ))}
              </section>
            )}
            {tab === "History" && runs.length === 0 && <section>No saved runs yet.</section>}
            {tab === "History" && runs.length > 1 && (
              <section>
                <label>
                  Saved run
                  <select value={runId} onChange={(event) => selectRun(event.target.value)}>
                    <option value="" disabled>Choose a saved run</option>
                    {[...runs].reverse().map((run) => (
                      <option key={run.run_id} value={run.run_id}>
                        {run.requirements_only ? "Requirements · " : ""}{run.query}
                        {run.created != null && ` · ${new Date(run.created * 1000).toLocaleString()}`}
                      </option>
                    ))}
                  </select>
                </label>
              </section>
            )}
            {state && tab === "History" && (
              <section>
                <h2>Workflow metrics</h2>
                <pre>{JSON.stringify(state.metrics, null, 2)}</pre>
                <h2>Approval and artifact history</h2>
                {state.history.map((event, i) => (
                  <details key={i}>
                    <summary>
                      Event {i + 1}:{" "}
                      {String((event as Record<string, unknown>).action)}
                    </summary>
                    <pre>{JSON.stringify(event, null, 2)}</pre>
                  </details>
                ))}
              </section>
            )}
            {state && state.run.run_id === runId && tab === "Exports" &&
              <Exports key={runBase} path={runBase} runId={state.run.run_id} run={state.run} />}
            {tab === "Delivery" && (runId
              ? <Delivery key={runBase} api={api} path={runBase + "/delivery"} runId={runId} />
              : <section>Generate a workflow from Requirements to start delivery.</section>)}
            {tab === "Incidents" && <Incidents key={base} api={api} path={base + "/incidents"} />}
            {tab === "Settings" && <Feedback key={base} api={api} base={base} />}
            {tab === "Settings" && (
              <section>
                <h2>Project settings</h2>
                <label>
                  Integration mode
                  <select
                    value={mode}
                    onChange={(e) => {
                      settingsDirty.current = true;
                      setMode(e.target.value);
                    }}
                  >
                    <option value="mock">Mock ? local records</option>
                    <option value="real">
                      Real ? configured REST services
                    </option>
                  </select>
                </label>
                <button
                  onClick={() =>
                    void action(async () => {
                      await api(base + "/settings", "PUT", {
                        integration_mode: mode,
                      });
                      settingsDirty.current = false;
                    })
                  }
                >
                  Save settings
                </button>
                <p>
                  Signed in as <strong>{username}</strong>. Everyone in this
                  classroom shares the workspace. Reviewer names are audit labels.
                </p>
                <p>
                  Set the LLM provider and credentials in .env. Configure models,
                  embeddings, OCR and integration destinations in sdlc/config.py.
                </p>
              </section>
            )}
          </>
        )}
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ProtectedRoute>{(session) => <App {...session} />}</ProtectedRoute>
  </React.StrictMode>,
);
