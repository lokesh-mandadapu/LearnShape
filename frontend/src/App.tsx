import { FormEvent, lazy, Suspense, useEffect, useRef, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { AnimatePresence, motion } from "framer-motion";
import { BookOpen, CarFront, FileText, GraduationCap, KeyRound, LayoutDashboard, Library as LibraryIcon, LogOut, Shield, Sparkles, UserRound } from "lucide-react";
import type { ArcadeState } from "./components/ArcadePhaser";
import { getEmptyGameQuestionState } from "./gameQuestionState";

const ArcadePhaser = lazy(() => import("./components/ArcadePhaser"));

const API = import.meta.env.VITE_API_BASE_URL?.replace(/\/+$/, "") || "/api/v1";

type TokenState = { access_token: string };

class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiError";
  }
}

function tokenClaims(token: string): { exp?: number; guest_session_id?: string } | null {
  const encoded = token.split(".")[1];
  if (!encoded) return null;
  try {
    const base64 = encoded.replace(/-/g, "+").replace(/_/g, "/");
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");
    return JSON.parse(atob(padded));
  } catch {
    return null;
  }
}

async function getRequestToken(path: string): Promise<string | null> {
  let token = localStorage.getItem("learnshape_token");
  if (!token || path.startsWith("/auth/")) return token;
  const claims = tokenClaims(token);
  if (!claims?.guest_session_id || !claims.exp || claims.exp * 1000 - Date.now() > 2 * 60 * 60 * 1000) {
    return token;
  }

  const response = await fetch(`${API}/auth/guest/refresh`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (response.status === 401) {
    localStorage.removeItem("learnshape_token");
    if (!["/login", "/register"].includes(window.location.pathname)) window.location.assign("/login");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error?.message || body.detail || "Unable to refresh guest session");
  }
  const refreshed = await response.json() as TokenState;
  token = refreshed.access_token;
  localStorage.setItem("learnshape_token", token);
  return token;
}

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = await getRequestToken(path);
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(`${API}${path}`, { ...options, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: "Request failed" }));
    if (response.status === 401 && token) {
      localStorage.removeItem("learnshape_token");
      if (!["/login", "/register"].includes(window.location.pathname)) window.location.assign("/login");
    }
    throw new ApiError(body.error?.message || body.detail || "Request failed", response.status);
  }
  return response.json();
}

function Shell({ children }: { children: React.ReactNode }) {
  const navigate = useNavigate();
  const location = useLocation();
  async function logout() {
    try {
      await api("/auth/logout", { method: "POST" });
    } catch (error) {
      console.warn("Server-side sign-out could not complete.", error);
    } finally {
      localStorage.removeItem("learnshape_token");
      navigate("/login");
    }
  }
  return (
    <div className="app-shell">
      <aside>
        <div className="brand"><GraduationCap /><span>LearnShape</span></div>
        <nav>
          <Link aria-label="Dashboard" title="Dashboard" className={location.pathname === "/" ? "active" : ""} to="/"><LayoutDashboard /><span>Dashboard</span></Link>
          <Link aria-label="Learn" title="Learn" className={location.pathname.startsWith("/library") || location.pathname.startsWith("/documents") || location.pathname.startsWith("/concept") ? "active" : ""} to="/library"><LibraryIcon /><span>Learn</span></Link>
          <Link aria-label="Practice" title="Practice" className={location.pathname.startsWith("/practice") ? "active" : ""} to="/practice"><BookOpen /><span>Practice</span></Link>
          <Link aria-label="Games" title="Games" className={location.pathname.startsWith("/games") ? "active" : ""} to="/games"><Sparkles /><span>Games</span></Link>
          <Link aria-label="Profile" title="Profile" className={location.pathname === "/profile" ? "active" : ""} to="/profile"><UserRound /><span>Profile</span></Link>
        </nav>
        <button className="logout" onClick={logout}><LogOut />Sign out</button>
      </aside>
      <main>
        <AnimatePresence mode="wait">
          <motion.div
            key={location.pathname}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.22, ease: "easeOut" }}
          >
            {children}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}

function AuthPage({ mode }: { mode: "login" | "register" }) {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState("");
  const [guestStarting, setGuestStarting] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const result = await api<TokenState>(`/auth/${mode}`, {
        method: "POST",
        body: JSON.stringify(mode === "register" ? { email, password, display_name: fullName } : { email, password }),
      });
      localStorage.setItem("learnshape_token", result.access_token);
      navigate("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    }
  }
  async function continueAsGuest() {
    setGuestStarting(true);
    setError("");
    try {
      const result = await api<TokenState>("/auth/guest", { method: "POST" });
      localStorage.setItem("learnshape_token", result.access_token);
      navigate("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to start a guest session");
    } finally {
      setGuestStarting(false);
    }
  }
  return (
    <div className="auth-page">
      <section className="auth-card">
        <div className="brand large"><GraduationCap /><span>LearnShape</span></div>
        <h1>{mode === "login" ? "Welcome back" : "Create your account"}</h1>
        <p>{mode === "login" ? "Continue building understanding." : "Turn documents into learning that adapts."}</p>
        <form onSubmit={submit}>
          {mode === "register" && <label>Full name<input value={fullName} onChange={e => setFullName(e.target.value)} required /></label>}
          <label>Email<input type="email" value={email} onChange={e => setEmail(e.target.value)} required /></label>
          <label>Password<input type="password" value={password} onChange={e => setPassword(e.target.value)} required minLength={8} /></label>
          {error && <div className="error">{error}</div>}
          <button className="primary" type="submit">{mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
        <button className="secondary guest-access" type="button" onClick={continueAsGuest} disabled={guestStarting}>
          {guestStarting ? "Starting guest session…" : "Continue as guest"}
        </button>
        <p className="guest-note">No registration required. Guest data expires after 24 hours of inactivity; uploaded PDFs are removed after 24 hours.</p>
        <Link to={mode === "login" ? "/register" : "/login"}>
          {mode === "login" ? "New here? Create an account" : "Already have an account? Sign in"}
        </Link>
      </section>
    </div>
  );
}

function Dashboard() {
  const [documents, setDocuments] = useState<any[]>([]);
  const [mastery, setMastery] = useState<any[]>([]);
  const [dashboard, setDashboard] = useState<any>(null);
  const [unfinishedGames, setUnfinishedGames] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([
      api<any>("/documents"),
      api<any[]>("/learning/mastery"),
      api<any>("/learning/dashboard"),
      api<any[]>("/games/sessions"),
    ]).then(([docData, masteryData, dashboardData, gameData]) => {
      setDocuments(docData.items || []);
      setMastery(masteryData);
      setDashboard(dashboardData);
      setUnfinishedGames(gameData);
    }).catch(err => setError(err instanceof Error ? err.message : "Unable to load dashboard"))
      .finally(() => setLoading(false));
  }, []);
  return (
    <Shell>
      <header className="page-header">
        <div><p className="eyebrow">Learning overview</p><h1>Good to see you</h1></div>
        <Link className="primary" to="/library"><FileText />Upload PDF</Link>
      </header>
      {loading && <div className="panel loading-state">Loading your learning progress…</div>}
      {error && <div className="error">{error}</div>}
      {!loading && !error &&
      <section className="stats-grid">
        <article><span>Documents</span><strong>{documents.length}</strong></article>
        <article><span>Concepts practiced</span><strong>{dashboard?.progress?.concepts_practiced || 0}</strong></article>
        <article><span>Average mastery</span><strong>{dashboard?.progress?.average_mastery || 0}%</strong></article>
      </section>
      }
      {!loading && !error && <section className="dashboard-games">
        <div className="section-heading">
          <div><p className="eyebrow">Practice by playing</p><h2>Choose a game</h2></div>
          <Link className="secondary" to="/games">Explore all games →</Link>
        </div>
        <div className="dashboard-game-grid">
          {gameModes.map(mode => {
            const Icon = mode.icon;
            const saved = unfinishedGames.find(game => game.game_type === mode.id);
            const destination = saved
              ? `/games/${saved.game_type}/${saved.document_id}/${saved.concept_id}/${saved.id}`
              : `/games?mode=${mode.id}`;
            return <article className={`dashboard-game game-${mode.color}`} key={mode.id}>
              <div className="game-mode-icon"><Icon /></div>
              <h3>{mode.title}</h3>
              <p>{mode.description}</p>
              <Link to={destination} className="game-card-action">{saved ? "Resume run" : "Choose a concept"} →</Link>
            </article>;
          })}
        </div>
      </section>}
      {!loading && !error &&
      <section className="content-grid">
        <article className="panel"><h2>Continue learning</h2>{mastery.length ? mastery.slice(0,5).map(m =>
          <Link className="row" key={m.concept_id} to={`/concept/${m.concept_id}`}><GraduationCap /><div><strong>{m.concept_name}</strong><span>{m.level} · {Math.round(m.mastery_score)}% mastery</span></div></Link>
        ) : <p className="empty">Start with a concept from your document library.</p>}</article>
        <article className="panel"><h2>Recommended next action</h2>{dashboard?.recommendations?.length ? dashboard.recommendations.map((rec: any) =>
          <Link className="row" key={rec.concept_id} to={`/concept/${rec.concept_id}`}><GraduationCap /><div><strong>{rec.action_type.replaceAll("_", " ")}</strong><span>{rec.reason}</span></div></Link>
        ) : <p className="empty">Practice a concept to generate a grounded recommendation.</p>}</article>
      </section>
      }
      {!loading && !error &&
      <section className="content-grid">
        <article className="panel"><h2>Weak concepts</h2>{dashboard?.weak_topics?.length ? dashboard.weak_topics.map((row: any) =>
          <Link className="row" key={row.concept_id} to={`/concept/${row.concept_id}`}><GraduationCap /><div><strong>{row.concept_name}</strong><span>{row.recent_accuracy}% recent accuracy</span></div></Link>
        ) : <p className="empty">No weak concepts detected yet.</p>}</article>
        <article className="panel"><h2>Recent activity</h2>{dashboard?.recent_activity?.length ? dashboard.recent_activity.slice(0,5).map((row: any) =>
          <div className="row" key={row.attempt_id}><BookOpen /><div><strong>{row.concept_name}</strong><span>{row.is_correct ? "Correct" : "Needs review"} · {row.score}%</span></div></div>
        ) : <p className="empty">Your attempts will appear here.</p>}</article>
      </section>
      }
      {/* Document shortcut remains available for direct library access. */}
      {!loading && !error && documents.length > 0 &&
      <section className="panel recent-documents"><h2>Recent documents</h2>{documents.slice(0,3).map(d =>
          <Link className="row" key={d.id} to={`/documents/${d.id}`}><BookOpen /><div><strong>{d.title}</strong><span>{d.status}</span></div></Link>
        )}</section>
      }
    </Shell>
  );
}

function Library() {
  const [documents, setDocuments] = useState<any[]>([]);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [uploadPercent, setUploadPercent] = useState(0);
  const [uploadBytes, setUploadBytes] = useState({ loaded: 0, total: 0 });
  const [uploadDocument, setUploadDocument] = useState<any>(null);
  const [processingStatus, setProcessingStatus] = useState<any>(null);
  const [retrying, setRetrying] = useState(false);
  async function load() {
    try { setDocuments((await api<any>("/documents")).items || []); } catch (err) { setError(String(err)); }
  }
  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!uploadDocument?.id || !["QUEUED", "UPLOADED", "PROCESSING", "EXTRACTING", "STRUCTURING", "CHUNKING", "ORGANIZING", "ANALYZING"].includes(uploadDocument.status)) return;
    let active = true;
    const poll = async () => {
      try {
        const status = await api<any>(`/documents/${uploadDocument.id}/status`);
        if (!active) return;
        setProcessingStatus(status);
        setUploadDocument((current: any) => ({ ...current, status: status.status }));
        if (["COMPLETED", "PARTIALLY_COMPLETED", "FAILED"].includes(status.status)) load();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "Unable to check processing status");
      }
    };
    poll();
    const timer = window.setInterval(poll, 1800);
    return () => { active = false; window.clearInterval(timer); };
  }, [uploadDocument?.id, uploadDocument?.status]);

  async function uploadFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.namedItem("pdf") as HTMLInputElement;
    if (!input.files?.length || uploading) return;
    const file = input.files[0];
    if (file.size > 15 * 1024 * 1024) {
      setError("PDF files must be 15 MB or smaller.");
      return;
    }
    setUploading(true); setError("");
    setUploadPercent(0);
    setUploadBytes({ loaded: 0, total: file.size });
    setUploadDocument(null);
    setProcessingStatus(null);
    const token = await getRequestToken("/documents");
    try {
      const document = await new Promise<any>((resolve, reject) => {
        const request = new XMLHttpRequest();
        request.open("POST", `${API}/documents`);
        if (token) request.setRequestHeader("Authorization", `Bearer ${token}`);
        request.upload.addEventListener("progress", event => {
          if (!event.lengthComputable) return;
          setUploadBytes({ loaded: event.loaded, total: event.total });
          setUploadPercent(Math.min(100, Math.round((event.loaded / event.total) * 100)));
        });
        request.addEventListener("load", () => {
          let response: any;
          try { response = request.responseText ? JSON.parse(request.responseText) : {}; }
          catch { reject(new Error("The server returned an invalid upload response.")); return; }
          if (request.status < 200 || request.status >= 300) {
            const detail = response.detail || response.error?.message;
            reject(new Error(typeof detail === "string" ? detail : "Upload failed"));
            return;
          }
          resolve(response);
        });
        request.addEventListener("error", () => reject(new Error("Network error while uploading the PDF.")));
        request.addEventListener("abort", () => reject(new Error("Upload was cancelled.")));
        const body = new FormData();
        body.append("file", file);
        request.send(body);
      });
      form.reset();
      setUploadPercent(100);
      setUploadDocument(document);
      await load();
    } catch (err) { setError(err instanceof Error ? err.message : "Upload failed"); }
    finally { setUploading(false); }
  }

  async function retryProcessing() {
    if (!uploadDocument?.id || retrying) return;
    setRetrying(true);
    setError("");
    try {
      const document = await api<any>(`/documents/${uploadDocument.id}/retry`, { method: "POST" });
      setUploadDocument(document);
      setProcessingStatus(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to retry document processing");
    } finally { setRetrying(false); }
  }

  const processingStages: Record<string, string> = {
    UPLOAD: "Validating PDF",
    EXTRACTION: "Extracting text and checking OCR",
    STRUCTURING: "Identifying document structure",
    CHUNKING: "Preparing learning material",
    ORGANIZATION: "Organizing concepts",
    ANALYSIS: "Generating semantic knowledge",
  };
  const activeStage = processingStatus?.current_stage || processingStatus?.status;
  const stageLabel = processingStages[activeStage] || "Preparing your document";
  const isProcessing = uploadDocument && ["QUEUED", "UPLOADED", "PROCESSING", "EXTRACTING", "STRUCTURING", "CHUNKING", "ORGANIZING", "ANALYZING"].includes(uploadDocument.status);
  return (
    <Shell>
      <header className="page-header"><div><p className="eyebrow">Source library</p><h1>Documents</h1></div></header>
      <section className="panel upload-panel">
        <form onSubmit={uploadFile}><div><strong>Upload learning material</strong><span>PDF, processed securely in your account</span></div>
          <input name="pdf" type="file" accept="application/pdf" required disabled={uploading} />
          <button className="primary" disabled={uploading}>{uploading ? "Uploading…" : "Upload PDF"}</button>
        </form>
        {error && <div className="error">{error}</div>}
        {uploading && <div className="upload-progress">
          <div className="progress-caption"><strong>Uploading PDF</strong><span>{uploadPercent}% · {uploadBytes.loaded.toLocaleString()} / {uploadBytes.total.toLocaleString()} bytes</span></div>
          <div className="upload-track"><span style={{ width: `${uploadPercent}%` }} /></div>
        </div>}
        {isProcessing && <div className="processing-status">
          <div className="processing-orbit" aria-hidden="true" />
          <div><strong>{stageLabel}</strong><span>{uploadDocument.title} · {uploadDocument.page_count} pages</span>
            {processingStatus && <span className="processing-counts">
              {processingStatus.extracted_page_count} of {processingStatus.page_count} pages extracted · {processingStatus.chunk_count} chunks prepared
              {processingStatus.ocr_page_count > 0 && <> · OCR used on {processingStatus.ocr_page_count} pages</>}
            </span>}
          </div>
          <div className="indeterminate-track"><span /></div>
        </div>}
        {uploadDocument && ["COMPLETED", "PARTIALLY_COMPLETED"].includes(uploadDocument.status) && <div className="upload-success">
          <div><strong>{uploadDocument.status === "COMPLETED" ? "Your document is ready" : "Processing finished with some limitations"}</strong><span>{uploadDocument.title} · {uploadDocument.page_count} pages · {uploadDocument.chunk_count} learning segments</span></div>
          <Link className="primary" to={`/documents/${uploadDocument.id}`}>Open document</Link>
        </div>}
        {uploadDocument?.status === "FAILED" && <div className="upload-failure">
          <div><strong>We couldn’t finish processing this document</strong><span>{processingStatus?.error_message || uploadDocument.error_message || "Try processing the PDF again."}</span></div>
          <button className="secondary" onClick={retryProcessing} disabled={retrying}>{retrying ? "Retrying…" : "Retry processing"}</button>
        </div>}
      </section>
      <section className="document-list">
        {documents.map(d => <div className="panel document-card" key={d.id}>
          <FileText /><Link to={`/documents/${d.id}`}><strong>{d.title}</strong><span>{d.page_count} pages · {d.status}</span></Link>
          {d.status === "COMPLETED" || d.status === "PARTIALLY_COMPLETED" ? <Link className="document-action" to={`/documents/${d.id}`}>Explore →</Link> : <span className="document-action">{d.status.toLowerCase()}</span>}
        </div>)}
        {!documents.length && <div className="panel empty">No documents uploaded yet.</div>}
      </section>
    </Shell>
  );
}

function KnowledgeExplorer() {
  const { id } = useParams();
  const [knowledge, setKnowledge] = useState<any>(null);
  const [openSubjects, setOpenSubjects] = useState<Record<string, boolean>>({});
  const [openChapters, setOpenChapters] = useState<Record<string, boolean>>({});
  useEffect(() => { if (id) api<any>(`/documents/${id}/knowledge`).then(setKnowledge).catch(() => setKnowledge(null)); }, [id]);
  return (
    <Shell>
      <header className="page-header"><div><p className="eyebrow">Knowledge explorer</p><h1>{knowledge?.title || "Document"}</h1></div></header>
      {!knowledge ? <div className="panel empty">Knowledge is unavailable or still processing.</div> :
        <div className="knowledge-layout">
          {knowledge.subjects.map((subject: any) => <section className="panel explorer-section" key={subject.id}>
            <button className="explorer-heading" onClick={() => setOpenSubjects(current => ({ ...current, [subject.id]: (current[subject.id] ?? true) === false }))}>
              <div><span>Subject</span><h2>{subject.name}</h2></div>
              <span className={openSubjects[subject.id] !== false ? "chevron open" : "chevron"}>⌄</span>
            </button>
            <AnimatePresence initial={false}>
              {openSubjects[subject.id] !== false && <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.22 }}>
            {subject.chapters.map((chapter: any) => <div className="chapter" key={chapter.id}>
              <button className="chapter-heading" onClick={() => setOpenChapters(current => ({ ...current, [chapter.id]: (current[chapter.id] ?? true) === false }))}>
                <h3>{chapter.title}</h3><span>{openChapters[chapter.id] !== false ? "−" : "+"}</span>
              </button>
              {openChapters[chapter.id] !== false && <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.18 }}>
              {chapter.topics.map((topic: any) => <div className="topic" key={topic.id}>
                <strong className="topic-title">{topic.title}</strong>
                <div className="concept-list">{topic.concepts.map((concept: any) =>
                  <article className="concept-card" key={concept.id}>
                    <strong>{concept.name}</strong>
                    <div className="concept-actions">
                      <Link to={`/concept/${concept.id}`}>Learn</Link>
                      <Link to={`/practice/concept/${concept.id}`}>Practice</Link>
                      <Link to={`/games?documentId=${id}&conceptId=${concept.id}`}>Games</Link>
                    </div>
                  </article>
                )}</div>
              </div>)}
              </motion.div>}
            </div>)}
              </motion.div>}
            </AnimatePresence>
          </section>)}
        </div>
      }
    </Shell>
  );
}

function LearningWorkspace() {
  const { conceptId } = useParams();
  const [intention, setIntention] = useState("LEARN_IT");
  const [content, setContent] = useState<any[]>([]);
  const [selectedRepresentation, setSelectedRepresentation] = useState("");
  const [loading, setLoading] = useState(true);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [error, setError] = useState("");

  async function load(nextIntention = intention) {
    if (!conceptId) return;
    setError(""); setLoading(true);
    try {
      const session = await api<any>("/learning/sessions", {
        method: "POST",
        body: JSON.stringify({ concept_id: conceptId, intention: nextIntention }),
      });
      setSessionId(session.id);
      setDocumentId(session.document_id);
      const rows = await api<any[]>(`/learning/concepts/${conceptId}/content?intention=${nextIntention}`);
      setContent(rows);
      const stuckPreference = ["real_world_example", "analogy", "step_by_step", "simple_explanation"]
        .find(type => type !== selectedRepresentation && rows.some(row => row.representation_type === type));
      setSelectedRepresentation(nextIntention === "IM_STUCK"
        ? stuckPreference || rows[0]?.representation_type || ""
        : rows[0]?.representation_type || "");
    } catch (err) { setError(err instanceof Error ? err.message : "Unable to load learning content"); }
    finally { setLoading(false); }
  }
  useEffect(() => { load(); }, [conceptId]);

  async function recordUnderstanding(understood: boolean) {
    if (!sessionId) return;
    try {
      await api("/learning/understanding", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId, understood, representation: selectedRepresentation }),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to save understanding");
    }
  }

  const selectedContent = content.find(row => row.representation_type === selectedRepresentation) || content[0];
  const representationLabel = (value: string) => value.replaceAll("_", " ").replace(/\b\w/g, letter => letter.toUpperCase());

  return (
    <Shell>
      <header className="page-header">
        <div><p className="eyebrow">Learning workspace</p><h1>{content[0]?.title?.split(" - ")[0] || "Concept"}</h1></div>
      </header>
      {error && <div className="error">{error}</div>}
      <nav className="learning-path-nav" aria-label="Learning actions">
        <span className="active">Learn Concept</span>
        <Link to={`/practice/concept/${conceptId}`}>Practice with Quiz</Link>
        <Link to={`/games?${new URLSearchParams({ ...(documentId ? { documentId } : {}), ...(conceptId ? { conceptId } : {}) }).toString()}`}>Play a Game</Link>
      </nav>
      {intention === "IM_STUCK" && <section className="stuck-banner">
        <div><strong>Let's approach this differently</strong><span>The workspace prioritizes simpler, smaller explanations and a new example.</span></div>
        <button onClick={() => setSelectedRepresentation("simple_explanation")}>Start with the simple explanation</button>
      </section>}
      {loading && <div className="panel loading-state">Preparing your source-grounded explanation…</div>}
      {!loading &&
      <div className="workspace-grid learning-workspace-grid">
        <section className="panel content-panel">
          <div className="representation-tabs" aria-label="Explanation formats">
            {content.map(row => <button
              key={row.representation_type}
              className={selectedRepresentation === row.representation_type ? "active" : ""}
              onClick={() => setSelectedRepresentation(row.representation_type)}
            >{representationLabel(row.representation_type)}</button>)}
          </div>
          <AnimatePresence mode="wait" initial={false}>
          {selectedContent ? <motion.article
            key={selectedContent.representation_type}
            className="representation-content"
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18, ease: "easeOut" }}
          >
            <div className="progress-line"><span>Learning progression</span><strong>{selectedRepresentation === "revision_notes" ? "Review" : "Understand"}</strong></div>
            <h2>{representationLabel(selectedContent.representation_type)}</h2>
            <p>{selectedContent.body?.text}</p>
            {selectedContent.source_refs?.length > 0 && <span className="source">Source: page {selectedContent.source_refs.map((r: any) => r.page_number).join(", ")}</span>}
            <div className="understanding-actions">
              <span>Did this explanation help?</span>
              <button className="secondary" onClick={() => recordUnderstanding(true)}>I understand</button>
              <button className="secondary negative" onClick={() => { recordUnderstanding(false); setIntention("IM_STUCK"); load("IM_STUCK"); }}>I'm still stuck</button>
            </div>
          </motion.article> : <motion.p key="empty" className="empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>No source-grounded explanation is available yet.</motion.p>}
          </AnimatePresence>
        </section>
      </div>
      }
    </Shell>
  );
}

function PracticeHub() {
  const [searchParams] = useSearchParams();
  const requestedDocumentId = searchParams.get("documentId");
  const requestedConceptId = searchParams.get("conceptId");
  const [documents, setDocuments] = useState<any[]>([]);
  const [documentId, setDocumentId] = useState("");
  const [concepts, setConcepts] = useState<any[]>([]);
  const [conceptId, setConceptId] = useState("");
  const [loading, setLoading] = useState(true);
  const [knowledgeLoading, setKnowledgeLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api<any>("/documents").then(result => {
      const ready = (result.items || []).filter((doc: any) => ["COMPLETED", "PARTIALLY_COMPLETED"].includes(doc.status));
      setDocuments(ready);
      setDocumentId(ready.some((doc: any) => doc.id === requestedDocumentId) ? requestedDocumentId! : ready[0]?.id || "");
    }).catch(err => setError(err instanceof Error ? err.message : "Unable to load documents"))
      .finally(() => setLoading(false));
  }, [requestedDocumentId]);

  useEffect(() => {
    if (!documentId) { setConcepts([]); setConceptId(""); return; }
    let active = true;
    setKnowledgeLoading(true);
    api<any>(`/documents/${documentId}/knowledge`).then(data => {
      if (!active) return;
      const rows = data.subjects.flatMap((subject: any) => subject.chapters.flatMap((chapter: any) =>
        chapter.topics.flatMap((topic: any) => topic.concepts.map((concept: any) => ({
          ...concept,
          path: `${chapter.title} / ${topic.title}`,
        }))),
      ));
      setConcepts(rows);
      setConceptId(rows.some((concept: any) => concept.id === requestedConceptId) ? requestedConceptId! : rows[0]?.id || "");
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Unable to load document concepts");
    }).finally(() => { if (active) setKnowledgeLoading(false); });
    return () => { active = false; };
  }, [documentId, requestedConceptId]);

  return (
    <Shell>
      <header className="page-header">
        <div><p className="eyebrow">Practice</p><h1>Build understanding through questions.</h1><p>Choose a processed source and focus on one of its concepts.</p></div>
      </header>
      {error && <div className="error">{error}</div>}
      {loading ? <div className="panel loading-state">Loading your learning library…</div> : !documents.length ?
        <div className="panel arcade-empty"><h2>No processed documents yet</h2><p>Upload and process a PDF before starting source-grounded practice.</p><Link className="primary" to="/library">Open Learn library</Link></div> :
        <section className="practice-hub panel">
          <label>Document<select value={documentId} onChange={event => setDocumentId(event.target.value)}>
            {documents.map(doc => <option value={doc.id} key={doc.id}>{doc.title}</option>)}
          </select></label>
          <label>Concept<select value={conceptId} onChange={event => setConceptId(event.target.value)} disabled={knowledgeLoading || !concepts.length}>
            {concepts.map(concept => <option value={concept.id} key={concept.id}>{concept.name}</option>)}
          </select></label>
          {knowledgeLoading && <p className="empty">Loading this document's concepts…</p>}
          {!knowledgeLoading && conceptId && <div className="practice-hub-action">
            <div><p className="eyebrow">{concepts.find(concept => concept.id === conceptId)?.path}</p><h2>{concepts.find(concept => concept.id === conceptId)?.name}</h2><p>Questions adapt to your recent results and update mastery when you submit answers.</p></div>
            <Link className="primary" to={`/practice/concept/${conceptId}`}>Start quiz practice →</Link>
          </div>}
          {!knowledgeLoading && !concepts.length && <p className="empty">No concepts are available for this document yet.</p>}
        </section>
      }
    </Shell>
  );
}

const gameModes = [
  { id: "quiz_challenge", title: "Quiz Challenge", icon: Sparkles, color: "cyan", description: "Build a streak by answering source-grounded questions.", how: "Answer five questions. Earn points and raise your difficulty as your streak grows." },
  { id: "car_racer", title: "Concept Racer", icon: CarFront, color: "violet", description: "Race through your learning material, one answer at a time.", how: "Correct answers boost your car along the track; every round moves you closer to the finish." },
  { id: "escape_room", title: "Escape Room", icon: KeyRound, color: "amber", description: "Solve concept clues to unlock each room.", how: "A correct solution opens the next door. Misses use one of your limited attempts." },
  { id: "boss_battle", title: "Boss Battle", icon: Shield, color: "magenta", description: "Face your toughest concepts and defend your mastery.", how: "Correct answers damage the boss. Wrong answers cost a shield, and rounds get harder." },
];
const gameLevelNames = ["Beginner", "Basic", "Intermediate", "Advanced", "Expert"];

function GamesArcade() {
  const [searchParams] = useSearchParams();
  const requestedDocumentId = searchParams.get("documentId");
  const requestedConceptId = searchParams.get("conceptId");
  const requestedMode = searchParams.get("mode");
  const [documents, setDocuments] = useState<any[]>([]);
  const [unfinished, setUnfinished] = useState<any[]>([]);
  const [documentId, setDocumentId] = useState("");
  const [concepts, setConcepts] = useState<any[]>([]);
  const [conceptId, setConceptId] = useState("");
  const [progressions, setProgressions] = useState<Record<string, any>>({});
  const [gameLevels, setGameLevels] = useState<Record<string, number>>({});
  const [quizTimerSeconds, setQuizTimerSeconds] = useState(0);
  const [loading, setLoading] = useState(true);
  const [knowledgeLoading, setKnowledgeLoading] = useState(false);
  const [error, setError] = useState("");
  const navigate = useNavigate();

  useEffect(() => {
    api<any[]>("/games/sessions").then(setUnfinished).catch(err => setError(err instanceof Error ? err.message : "Unable to load unfinished games"));
    api<any>("/documents").then(result => {
      const ready = (result.items || []).filter((doc: any) => ["COMPLETED", "PARTIALLY_COMPLETED"].includes(doc.status));
      setDocuments(ready);
      setDocumentId(ready.some((doc: any) => doc.id === requestedDocumentId) ? requestedDocumentId! : ready[0]?.id || "");
    }).catch(err => setError(err instanceof Error ? err.message : "Unable to load documents"))
      .finally(() => setLoading(false));
  }, [requestedDocumentId]);

  useEffect(() => {
    if (!documentId) { setConcepts([]); setConceptId(""); return; }
    let active = true;
    setKnowledgeLoading(true);
    api<any>(`/documents/${documentId}/knowledge`).then(data => {
      if (!active) return;
      const rows = data.subjects.flatMap((subject: any) => subject.chapters.flatMap((chapter: any) =>
        chapter.topics.flatMap((topic: any) => topic.concepts.map((concept: any) => ({
          ...concept,
          path: `${chapter.title} / ${topic.title}`,
          document_id: documentId,
        }))),
      ));
      setConcepts(rows);
      setConceptId(rows.some((concept: any) => concept.id === requestedConceptId) ? requestedConceptId! : rows[0]?.id || "");
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Unable to load concepts");
    }).finally(() => { if (active) setKnowledgeLoading(false); });
    return () => { active = false; };
  }, [documentId, requestedConceptId]);

  useEffect(() => {
    if (!documentId || !conceptId || knowledgeLoading) {
      setProgressions({});
      return;
    }
    let active = true;
    Promise.all(gameModes.map(async gameMode => {
      const query = new URLSearchParams({
        document_id: documentId,
        concept_id: conceptId,
        game_type: gameMode.id,
      });
      return [gameMode.id, await api<any>(`/games/progression?${query}`)] as const;
    })).then(rows => {
      if (!active) return;
      const values = Object.fromEntries(rows);
      setProgressions(values);
      setGameLevels(current => Object.fromEntries(gameModes.map(gameMode => [
        gameMode.id,
        Math.min(current[gameMode.id] || 1, values[gameMode.id]?.unlocked_level || 1),
      ])));
    }).catch(err => {
      if (active) setError(err instanceof Error ? err.message : "Unable to load game progress");
    });
    return () => { active = false; };
  }, [conceptId, documentId, knowledgeLoading]);

  return (
    <Shell>
      <header className="page-header arcade-header">
        <div><p className="eyebrow">LearnShape arcade</p><h1>Make learning a little more playable.</h1><p>Choose a real concept, then take on a mode built around it. Complete five questions with at least 80% accuracy and 400 points to unlock the next level.</p></div>
      </header>
      {error && <div className="error">{error}</div>}
      {unfinished.length > 0 && <section className="unfinished-games">
        <p className="eyebrow">Saved runs</p>
        <h2>Pick up where you left off</h2>
        <div>{unfinished.map(game => {
          const gameMode = gameModes.find(item => item.id === game.game_type);
          return <button className="secondary" key={game.id} onClick={() => navigate(`/games/${game.game_type}/${game.document_id}/${game.concept_id}/${game.id}`)}>
            {gameMode?.title || "Learning game"} · Round {(game.correct_count || 0) + (game.incorrect_count || 0)} · {game.score} points
          </button>;
        })}</div>
      </section>}
      {loading ? <div className="panel loading-state">Loading your learning library…</div> : !documents.length ?
        <div className="panel arcade-empty"><h2>No processed documents yet</h2><p>Upload and process a PDF before starting a grounded game.</p><Link className="primary" to="/library">Open library</Link></div> :
        <>
          <section className="game-setup">
            <label>Document<select value={documentId} onChange={event => setDocumentId(event.target.value)}>
              {documents.map(doc => <option value={doc.id} key={doc.id}>{doc.title}</option>)}
            </select></label>
            <label>Concept<select value={conceptId} onChange={event => setConceptId(event.target.value)} disabled={knowledgeLoading || !concepts.length}>
              {concepts.map(concept => <option value={concept.id} key={concept.id}>{concept.name}</option>)}
            </select></label>
            <span>{knowledgeLoading ? "Finding concepts…" : `${concepts.length} source concepts available`}</span>
          </section>
          <section className="game-mode-grid">
            {gameModes.map(mode => {
              const Icon = mode.icon;
              const results = progressions[mode.id]?.level_results || [];
              const selectedLevelStars = Math.max(
                0,
                ...results.filter((result: any) => result.level === (gameLevels[mode.id] || 1))
                  .map((result: any) => result.stars || 0),
              );
              return <article className={`game-mode game-${mode.color} ${requestedMode === mode.id ? "game-mode-selected" : ""}`} key={mode.id}>
                <div className="game-mode-icon"><Icon /></div>
                <p className="eyebrow">Interactive learning</p>
                <h2>{mode.title}</h2><p>{mode.description}</p>
                <details><summary>How to play</summary><p>{mode.how}</p></details>
                <div className="game-mode-footer"><span>{concepts.find(concept => concept.id === conceptId)?.name || "Select a concept"} · Adaptive difficulty</span>
                  <label className="game-level-picker">Level
                    <select
                      value={gameLevels[mode.id] || 1}
                      disabled={!progressions[mode.id]}
                      onChange={event => setGameLevels(current => ({ ...current, [mode.id]: Number(event.target.value) }))}
                    >
                      {Array.from({ length: progressions[mode.id]?.unlocked_level || 1 }, (_value, index) =>
                        <option key={index + 1} value={index + 1}>Level {index + 1} · {gameLevelNames[index]}</option>,
                      )}
                    </select>
                    <span>{progressions[mode.id]?.unlocked_level || 1}/5 unlocked · best {progressions[mode.id]?.best_scores?.[String(gameLevels[mode.id] || 1)] || 0} pts · {selectedLevelStars} stars</span>
                  </label>
                  {mode.id === "quiz_challenge" && <label className="game-level-picker">Clock
                    <select value={quizTimerSeconds} onChange={event => setQuizTimerSeconds(Number(event.target.value))}>
                      <option value={0}>Untimed</option>
                      <option value={60}>60 seconds</option>
                    </select>
                    <span>Per question</span>
                  </label>}
                  <button className="primary" disabled={!conceptId || knowledgeLoading || !progressions[mode.id]} onClick={() => navigate(`/games/${mode.id}/${documentId}/${conceptId}?level=${gameLevels[mode.id] || 1}&timer=${mode.id === "quiz_challenge" ? quizTimerSeconds : 0}`)}>Enter game <span aria-hidden="true">↗</span></button>
                </div>
              </article>;
            })}
          </section>
        </>
      }
    </Shell>
  );
}

function GameExperience() {
  const { gameType = "quiz_challenge", docId, conceptId = "", sessionId } = useParams();
  const [gameParams] = useSearchParams();
  const navigate = useNavigate();
  const gameLevel = Math.min(5, Math.max(1, Number(gameParams.get("level")) || 1));
  const requestedTimerSeconds = Math.min(300, Math.max(0, Number(gameParams.get("timer")) || 0));
  const [questions, setQuestions] = useState<any[]>([]);
  const [session, setSession] = useState<any>(null);
  const [index, setIndex] = useState(0);
  const [answer, setAnswer] = useState("");
  const [feedback, setFeedback] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [sessionExpired, setSessionExpired] = useState(false);
  const [score, setScore] = useState(0);
  const [streak, setStreak] = useState(0);
  const [bestStreak, setBestStreak] = useState(0);
  const [correctCount, setCorrectCount] = useState(0);
  const [incorrectCount, setIncorrectCount] = useState(0);
  const [lives, setLives] = useState(3);
  const [finished, setFinished] = useState(false);
  const [victory, setVictory] = useState(false);
  const [difficulty, setDifficulty] = useState(gameLevel);
  const [checkpointReady, setCheckpointReady] = useState(false);
  const [engineOutcome, setEngineOutcome] = useState<{ id: number; correct: boolean } | null>(null);
  const [continueToken, setContinueToken] = useState(0);
  const [soundEnabled, setSoundEnabled] = useState(false);
  const [musicEnabled, setMusicEnabled] = useState(false);
  const [arcadeState, setArcadeState] = useState<ArcadeState>({});
  const [timerSeconds, setTimerSeconds] = useState(requestedTimerSeconds);
  const [timeLeft, setTimeLeft] = useState(requestedTimerSeconds);
  const [timedOut, setTimedOut] = useState(false);
  const [bankAvailableCount, setBankAvailableCount] = useState(0);
  const [bankTotalCount, setBankTotalCount] = useState(0);
  const [bankTargetCount, setBankTargetCount] = useState(0);
  const [bankStatus, setBankStatus] = useState("empty");
  const [bankStatusLoaded, setBankStatusLoaded] = useState(false);
  const [bankMessage, setBankMessage] = useState("");
  const [bankSourceInsufficient, setBankSourceInsufficient] = useState(false);
  const [completionSummary, setCompletionSummary] = useState<any>({});
  const timeoutHandled = useRef(false);
  const usedQuestionIds = useRef(new Set<string>());
  const pendingSessionRequests = useRef(new Map<string, Promise<any>>());
  const questionBankRequests = useRef(new Map<string, Promise<any>>());
  const [questionLoadAttempt, setQuestionLoadAttempt] = useState(0);
  const mode = gameModes.find(item => item.id === gameType) || gameModes[0];
  const question = questions[0];

  useEffect(() => {
    let active = true;
    const sessionRequest = sessionId ? api<any>(`/games/sessions/${sessionId}`) : Promise.resolve(null);
    const getBankRequest = () => {
      const cached = questionBankRequests.current.get(conceptId);
      if (cached) return cached;
      const bankRequest = (async () => {
        let questions: any[] = [];
        let generationError = "";
        try {
          questions = await api<any[]>(`/learning/concepts/${conceptId}/practice`, {
            method: "POST",
            body: JSON.stringify({ count: 20, question_types: ["mcq"] }),
          });
        } catch (err) {
          generationError = err instanceof Error ? err.message : "Question generation failed.";
        }
        const status = await api<any>(`/learning/concepts/${conceptId}/question-bank`);
        return { questions, status, generationError };
      })();
      questionBankRequests.current.set(conceptId, bankRequest);
      bankRequest.catch(() => {
        if (questionBankRequests.current.get(conceptId) === bankRequest) {
          questionBankRequests.current.delete(conceptId);
        }
      });
      return bankRequest;
    };

    const bankRequest = sessionId
      ? sessionRequest.then(async gameSession => {
        const cached = questionBankRequests.current.get(conceptId);
        if (cached) return cached;
        if (gameSession?.status === "COMPLETED") {
          return {
            questions: [],
            status: await api<any>(`/learning/concepts/${conceptId}/question-bank`),
            generationError: "",
          };
        }
        return getBankRequest();
      })
      : getBankRequest();
    const createSessionRequest = sessionId
      ? sessionRequest
      : bankRequest.then(bank => {
        if (!bank.questions.length || bank.generationError) return null;
        const requestKey = `${gameType}:${docId}:${conceptId}:${gameLevel}:${requestedTimerSeconds}`;
        const pendingRequest = pendingSessionRequests.current.get(requestKey);
        if (pendingRequest) return pendingRequest;
        const createdSession = api<any>("/games/sessions", {
          method: "POST",
          body: JSON.stringify({
            document_id: docId,
            concept_id: conceptId,
            game_type: gameType,
            difficulty: gameLevel,
            timer_seconds: gameType === "quiz_challenge" ? requestedTimerSeconds : 0,
          }),
        });
        pendingSessionRequests.current.set(requestKey, createdSession);
        const clearPendingRequest = () => {
          if (pendingSessionRequests.current.get(requestKey) === createdSession) {
            pendingSessionRequests.current.delete(requestKey);
          }
        };
        createdSession.then(clearPendingRequest, clearPendingRequest);
        return createdSession;
      });

    Promise.all([createSessionRequest, bankRequest]).then(([gameSession, bank]) => {
      if (!active) return;
      const pools = bank.questions;
      setSession(gameSession);
      setSessionExpired(false);
      setError(bank.status.status === "failed" ? "" : bank.generationError || "");
      const attempts = gameSession?.attempts || [];
      usedQuestionIds.current = new Set(attempts.map((row: any) => row.question_id));
      setIndex(attempts.length);
      setCheckpointReady(attempts.length > 0 && gameSession?.status !== "COMPLETED");
      setEngineOutcome(null);
      setContinueToken(0);
      setArcadeState(gameSession?.game_state || {});
      const activeTimer = gameSession?.timer_seconds ?? requestedTimerSeconds;
      setTimerSeconds(activeTimer);
      setTimeLeft(activeTimer);
      setTimedOut(false);
      timeoutHandled.current = false;
      setCompletionSummary(gameSession?.summary || {});
      setBankTotalCount(bank.status.total_questions || 0);
      setBankAvailableCount(bank.status.unseen_questions || 0);
      setBankTargetCount(bank.status.target_count || 0);
      setBankStatus(bank.status.status || "empty");
      setBankStatusLoaded(true);
      setBankMessage(bank.status.message || "");
      setBankSourceInsufficient(Boolean(bank.status.source_insufficient));
      setScore(gameSession?.score || 0);
      setCorrectCount(gameSession?.correct_count || 0);
      setIncorrectCount(gameSession?.incorrect_count || 0);
      setLives(
        gameSession?.game_state?.lives
          ?? Math.max(0, 3 - (gameSession?.incorrect_count || 0)),
      );
      setDifficulty(gameSession?.difficulty || gameLevel);
      let runStreak = 0;
      let longestStreak = 0;
      attempts.forEach((row: any) => {
        runStreak = row.is_correct ? runStreak + 1 : 0;
        longestStreak = Math.max(longestStreak, runStreak);
      });
      setStreak(runStreak);
      setBestStreak(longestStreak);
      if (gameSession?.status === "COMPLETED") {
        setFinished(true);
        setVictory(gameSession.summary?.won ?? false);
      }
      if (!sessionId && gameSession?.id) {
        const resolvedGameType = gameSession.game_type || gameType;
        const resolvedDocumentId = gameSession.document_id || docId;
        const resolvedConceptId = gameSession.concept_id || conceptId;
        if (resolvedDocumentId && resolvedConceptId) {
          navigate(
            `/games/${resolvedGameType}/${resolvedDocumentId}/${resolvedConceptId}/${gameSession.id}?level=${gameSession.difficulty || gameLevel}&timer=${activeTimer}`,
            { replace: true },
          );
        }
      }
      const available = pools.filter((row: any) => !usedQuestionIds.current.has(row.id));
      available.sort((left: any, right: any) =>
        Math.abs(left.difficulty - gameLevel) - Math.abs(right.difficulty - gameLevel));
      setQuestions(available);
    }).catch(err => {
      if (active) {
        setError(err instanceof Error ? err.message : "Unable to start this game");
        setSessionExpired(Boolean(sessionId && err instanceof ApiError && err.status === 404));
      }
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [conceptId, docId, gameLevel, gameType, navigate, questionLoadAttempt, requestedTimerSeconds, sessionId]);

  const retryQuestionLoad = () => {
    questionBankRequests.current.delete(conceptId);
    setError("");
    setBankStatusLoaded(false);
    setSessionExpired(false);
    setLoading(true);
    setQuestionLoadAttempt(attempt => attempt + 1);
  };

  useEffect(() => {
    if (
      gameType !== "quiz_challenge" ||
      timerSeconds <= 0 ||
      !checkpointReady ||
      feedback ||
      finished ||
      loading
    ) return;
    const timerId = window.setInterval(() => setTimeLeft(value => Math.max(0, value - 1)), 1000);
    return () => window.clearInterval(timerId);
  }, [checkpointReady, feedback, finished, gameType, index, loading, timerSeconds]);

  useEffect(() => {
    if (timeLeft === 0 && timerSeconds > 0 && checkpointReady && !feedback && !submitting && !timeoutHandled.current) {
      timeoutHandled.current = true;
      void submit(null, true);
    }
  }, [checkpointReady, feedback, submitting, timeLeft, timerSeconds]);

  const complete = async (won: boolean) => {
    let actualWin = won;
    if (session?.id) {
      try {
        const result = await api<any>(`/games/${session.id}/complete`, { method: "POST", body: JSON.stringify({ won }) });
        setCompletionSummary(result.summary || {});
        actualWin = result.summary?.won ?? won;
      } catch (err) {
        setError(err instanceof Error ? err.message : "Your game result could not be saved.");
        return;
      }
    }
    setVictory(actualWin);
    setFinished(true);
  };

  async function submit(answerOverride: string | null = null, wasTimedOut = false) {
    const submittedAnswer = answerOverride === null ? (wasTimedOut ? "" : answer) : answerOverride;
    if ((!submittedAnswer && !wasTimedOut) || !session || !question || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const result = await api<any>("/games/quiz/attempt", {
        method: "POST",
        body: JSON.stringify({
          game_session_id: session.id,
          question_id: question.id,
          answer: wasTimedOut ? null : submittedAnswer,
          round_number: index + 1,
          game_state: arcadeState,
        }),
      });
      setFeedback(result);
      setTimedOut(wasTimedOut);
      setEngineOutcome({ id: Date.now(), correct: result.is_correct });
      setScore(result.session_score);
      setSession((current: any) => ({ ...current, score: result.session_score, level_reached: result.level_reached }));
      const nextCorrect = correctCount + (result.is_correct ? 1 : 0);
      const nextStreak = result.is_correct ? streak + 1 : 0;
      usedQuestionIds.current.add(question.id);
      setBankAvailableCount(value => Math.max(0, value - 1));
      setCorrectCount(nextCorrect);
      if (!result.is_correct) setIncorrectCount(value => value + 1);
      setStreak(nextStreak);
      setBestStreak(current => Math.max(current, nextStreak));
      if (!result.is_correct) setLives(value => Math.max(0, value - 1));
      const targetDifficulty = result.is_correct
        ? Math.min(5, difficulty + (nextStreak >= 2 ? 1 : 0))
        : Math.max(1, difficulty - 1);
      setDifficulty(targetDifficulty);
    } catch (err) {
      if (wasTimedOut) setTimedOut(true);
      setError(err instanceof Error ? err.message : "Could not submit this answer");
    } finally { setSubmitting(false); }
  }

  async function nextQuestion() {
    if ((gameType === "boss_battle" || gameType === "escape_room") && lives <= 0) {
      await complete(false);
      return;
    }
    if (gameType === "boss_battle" && bossHealth <= 0) {
      await complete(true);
      return;
    }
    const nextIndex = index + 1;
    if (nextIndex >= rounds) {
      await complete(
        gameType === "escape_room" ? correctCount >= Math.min(4, rounds) :
        gameType === "boss_battle" ? bossHealth <= 0 : true,
      );
      return;
    }
    let remaining = questions.slice(1);
    const preferredIndex = remaining.findIndex(row => row.difficulty === difficulty);
    if (preferredIndex >= 0) {
      remaining = [remaining[preferredIndex], ...remaining.filter((_row, rowIndex) => rowIndex !== preferredIndex)];
    } else if (remaining.length) {
      const nearestIndex = remaining.reduce((best, row, rowIndex) =>
        Math.abs(row.difficulty - difficulty) < Math.abs(remaining[best].difficulty - difficulty) ? rowIndex : best, 0);
      remaining = [remaining[nearestIndex], ...remaining.filter((_row, rowIndex) => rowIndex !== nearestIndex)];
      setDifficulty(remaining[0].difficulty);
    } else {
      setLoading(true);
      try {
        const rows = await api<any[]>(`/learning/concepts/${conceptId}/practice`, {
          method: "POST",
          body: JSON.stringify({ count: 1, difficulty }),
        });
        const fresh = rows.find(row => !usedQuestionIds.current.has(row.id));
        if (fresh) remaining.unshift(fresh);
        const status = await api<any>(`/learning/concepts/${conceptId}/question-bank`);
        setBankTotalCount(status.total_questions || 0);
        setBankAvailableCount(status.unseen_questions || 0);
        setBankTargetCount(status.target_count || 0);
        setBankStatus(status.status || "empty");
        setBankStatusLoaded(true);
        setBankMessage(status.message || "");
        setBankSourceInsufficient(Boolean(status.source_insufficient));
      }
      catch (err) { setError(err instanceof Error ? err.message : "Unable to load the next question"); return; }
      finally { setLoading(false); }
    }
    if (!remaining.length) {
      await complete(
        gameType === "escape_room"
          ? correctCount >= Math.min(4, rounds)
          : gameType !== "boss_battle" || bossHealth <= 0,
      );
      return;
    }
    setQuestions(remaining);
    setIndex(nextIndex);
    setAnswer("");
    setFeedback(null);
    setTimedOut(false);
    setError("");
    setCheckpointReady(false);
    setContinueToken(value => value + 1);
    setTimeLeft(timerSeconds);
    timeoutHandled.current = false;
  }

  const rounds = Math.min(5, Math.max(1, session?.question_count || questions.length + index));
  const answered = Math.min(index + (feedback ? 1 : 0), rounds);
  const bossDamage = Math.ceil(100 / Math.max(1, rounds));
  const bossHealth = Math.max(0, 100 - correctCount * bossDamage);
  const Icon = mode.icon;
  const activeGameLevel = session?.level_reached || gameLevel;
  const emptyQuestionState = getEmptyGameQuestionState(
    bankTotalCount,
    bankAvailableCount,
    bankMessage,
  );
  const phaserMode = (["quiz_challenge", "car_racer", "escape_room", "boss_battle"].includes(gameType)
    ? gameType
    : "quiz_challenge") as "quiz_challenge" | "car_racer" | "escape_room" | "boss_battle";
  const freshGamePath = docId
    ? `/games/${gameType}/${docId}/${conceptId}?level=${gameLevel}`
    : `/games/${gameType}/concept/${conceptId}?level=${gameLevel}`;

  return (
    <Shell>
      <div className={`game-stage game-stage-${mode.color}`}>
        <header className="game-topbar">
          <Link to="/games" className="back-to-arcade">← Arcade</Link>
          <div><span className="eyebrow">{mode.title}</span><strong>{session?.score ?? score} points</strong></div>
          {gameType === "quiz_challenge" && <div className="game-streak">STREAK <strong>{streak}</strong></div>}
          <span className="game-difficulty">LEVEL {activeGameLevel} · QUESTION {Math.min(index + 1, rounds)}</span>
        </header>
        {loading && <div className="game-loading"><span className="loading-pulse" />Preparing or generating source questions…</div>}
        {error && <div className="error game-error">{error}</div>}
        {!loading && finished &&
          <motion.section className="game-result" initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }}>
            <div className="result-sigil"><Icon /></div>
            <p className="eyebrow">{mode.title} complete</p>
            <h1>{victory ? "Run complete." : "One more run?"}</h1>
            <p>{answered
              ? `${correctCount} of ${answered} correct · ${Math.round((correctCount / answered) * 100)}% accuracy · mastery updated`
              : "No questions were answered, so mastery was not changed."}</p>
            <div className="result-stats"><div><strong>{score}</strong><span>Score</span></div><div><strong>{bestStreak}</strong><span>Best streak</span></div><div><strong>{completionSummary.stars || 0} / 3</strong><span>Stars</span></div></div>
            <p className="game-reward">{completionSummary.reward_points || 0} reward points earned
              {completionSummary.unlocks_next_level ? ` · Level ${activeGameLevel + 1} unlocked` : ""}
            </p>
            {completionSummary.rewards?.length > 0 && <p className="game-reward-badges">{completionSummary.rewards.join(" · ")}</p>}
            <Link to="/profile" className="primary">See mastery progress</Link>
            <Link to="/games" className="result-secondary">Choose another mode</Link>
          </motion.section>
        }
        {!loading && !finished &&
          <div className={`game-body game-body-${gameType}`}>
            <section className="arcade-controls" aria-label="Game settings">
              <span>{checkpointReady ? "Challenge ready" : "Play to unlock a question"} · {bankStatusLoaded
                ? `${bankAvailableCount} available to play / ${bankTotalCount} validated source-grounded MCQs · ${bankStatus}`
                : "Question bank status unavailable"}</span>
              <div>
                <button type="button" className={soundEnabled ? "active" : ""} aria-pressed={soundEnabled} onClick={() => setSoundEnabled(value => !value)}>Sound {soundEnabled ? "on" : "off"}</button>
                <button type="button" className={musicEnabled ? "active" : ""} aria-pressed={musicEnabled} onClick={() => setMusicEnabled(value => !value)}>Music {musicEnabled ? "on" : "off"}</button>
              </div>
            </section>
            {bankStatusLoaded && bankTotalCount < bankTargetCount && <section className={`game-bank-notice ${bankSourceInsufficient ? "insufficient" : ""}`} role="status" aria-live="polite">
              <div>
                <strong>{bankSourceInsufficient
                  ? "This source has no complete question-supporting evidence for questions yet."
                  : bankTotalCount === 0
                    ? "No validated questions are available yet."
                    : `Only ${bankTotalCount} validated question${bankTotalCount === 1 ? "" : "s"} are available.`}</strong>
                <p>{bankMessage || `The selected excerpts support at most ${bankTargetCount} distinct evidence units. Only questions that pass validation can be played.`}</p>
              </div>
              {(bankStatus === "partial" || bankStatus === "failed") &&
                <button type="button" className="secondary" onClick={retryQuestionLoad} disabled={loading}>
                  {bankTotalCount ? "Retry for more questions" : "Retry question generation"}
                </button>}
              <Link to="/games">Choose another concept</Link>
            </section>}
            {questions.length > 0 && <Suspense fallback={<div className="phaser-arcade game-engine-loading">Loading game engine…</div>}>
              <ArcadePhaser
                mode={phaserMode}
                level={activeGameLevel}
                outcome={engineOutcome}
                continueToken={continueToken}
                questionCount={rounds}
                soundEnabled={soundEnabled}
                musicEnabled={musicEnabled}
                initialState={arcadeState}
                onCheckpoint={state => {
                  setArcadeState(state);
                  if (typeof state.lives === "number") setLives(state.lives);
                  setCheckpointReady(true);
                }}
              />
            </Suspense>}
            {checkpointReady && question &&
            <motion.section className="quiz-layout game-question" key={question.id} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
              <div className="quiz-progress-row">
                <span>ROUND {index + 1} / {rounds}</span>
                <span>DIFFICULTY {question.difficulty}</span>
                {gameType === "quiz_challenge" && timerSeconds > 0 && <span>{timeLeft}s</span>}
              </div>
              <div className="question-progress"><span style={{ width: `${(answered / rounds) * 100}%` }} /></div>
              <h1>{question.prompt}</h1>
              {question.source_refs?.length > 0 && <span className="source game-question-source">Source page{question.source_refs.length > 1 ? "s" : ""} {question.source_refs.map((source: any) => source.page_number).filter((page: number) => page != null).join(", ")}</span>}
              {question.question_type === "mcq" ?
                <div className="quiz-options">{question.options.map((option: any, optionIndex: number) =>
                  <motion.button
                    key={option.id}
                    className={`${answer === option.id ? "selected" : ""} ${feedback && answer === option.id ? feedback.is_correct ? "answer-correct" : "answer-wrong" : ""}`}
                    whileHover={!feedback ? { y: -2 } : undefined}
                    whileTap={!feedback ? { scale: 0.99 } : undefined}
                    disabled={Boolean(feedback)}
                    onClick={() => setAnswer(option.id)}
                  ><span className="option-key">{String.fromCharCode(65 + optionIndex)}</span>{option.text}</motion.button>
                )}</div> :
                <textarea value={answer} disabled={Boolean(feedback)} onChange={event => setAnswer(event.target.value)} placeholder="Write your answer…" />}
              <AnimatePresence>
                {feedback && <motion.div className={`feedback ${feedback.is_correct ? "correct" : "incorrect"}`} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }}>
                  <strong>{timedOut ? "Time is up. Review the explanation." : feedback.is_correct ? "Nice work. That’s correct." : "Not quite. Learn from the clue."}</strong>
                  <p>{feedback.feedback?.explanation}</p><span>+{feedback.points_earned} points · Mastery {Math.round(feedback.mastery.mastery_score)}%</span>
                </motion.div>}
              </AnimatePresence>
              <div className="game-question-actions">
                {!feedback ? <button className="primary" disabled={(!answer && !timedOut) || submitting} onClick={() => timedOut ? submit(null, true) : submit()}>{submitting ? "Checking…" : timedOut ? "Retry timed-out answer" : "Lock in answer"}</button> :
                  <button className="primary" onClick={nextQuestion}>{index + 1 >= rounds ? "See results" : "Next round"} <span>→</span></button>}
              </div>
            </motion.section>
            }
          </div>
        }
        {!loading && !question && !finished && <div className="game-result">
          {sessionExpired ? <>
            <h2>This game session has expired or is no longer available.</h2>
            <p>Your saved run could not be resumed. Start a fresh run to continue with the current question bank.</p>
            <Link to={freshGamePath} className="primary">Start a fresh game</Link>
          </> : bankStatusLoaded ? <>
            <h2>{emptyQuestionState.title}</h2>
            <p>{emptyQuestionState.description}</p>
            {error && bankStatus !== "failed" &&
              <button type="button" className="secondary" onClick={retryQuestionLoad}>Retry loading questions</button>}
            {session?.status === "IN_PROGRESS" && bankStatusLoaded &&
              <button type="button" className="secondary" onClick={() => void complete(false)}>End this run</button>}
          </> : <>
            <h2>The question bank could not be loaded.</h2>
            <p>{error || "The game could not retrieve the current question-bank status."}</p>
            <button type="button" className="secondary" onClick={retryQuestionLoad}>Retry loading questions</button>
          </>}
          <Link to={`/concept/${conceptId}`} className="result-secondary">Review concept</Link>
          <Link to="/games" className="primary">Return to arcade</Link>
        </div>}
      </div>
    </Shell>
  );
}

function Profile() {
  const [mastery, setMastery] = useState<any[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  useEffect(() => {
    api<any[]>("/learning/mastery").then(setMastery).catch(() => setMastery([]));
    api<any[]>("/learning/history").then(setHistory).catch(() => setHistory([]));
  }, []);
  return (
    <Shell>
      <header className="page-header"><div><p className="eyebrow">Learner profile</p><h1>Progress</h1></div></header>
      <section className="mastery-list">
        {mastery.map(row => <article className="panel" key={row.concept_id}>
          <div><strong>{row.concept_name}</strong><span>{row.level}</span></div>
          <div className="progress"><span style={{ width: `${row.mastery_score}%` }} /></div>
          <div className="mastery-meta"><span>{row.total_attempts} attempts</span><span>{Math.round(row.recent_accuracy)}% recent accuracy</span></div>
        </article>)}
        {!mastery.length && <div className="panel empty">Complete practice to build your learning history.</div>}
      </section>
      <section className="panel learning-history">
        <h2>Learning history</h2>
        {history.map(row => <div className="history-row" key={row.attempt_id}>
          <div><strong>{row.concept_name}</strong><span>{row.question_prompt}</span></div>
          <div><strong className={row.is_correct ? "correct-text" : "incorrect-text"}>{row.score}%</strong><span>Difficulty {row.difficulty}</span></div>
        </div>)}
        {!history.length && <p className="empty">No attempts recorded yet.</p>}
      </section>
    </Shell>
  );
}

function ProtectedApp({ children }: { children: React.ReactNode }) {
  const token = localStorage.getItem("learnshape_token");
  if (!token) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route path="/" element={<ProtectedApp><Dashboard /></ProtectedApp>} />
      <Route path="/library" element={<ProtectedApp><Library /></ProtectedApp>} />
      <Route path="/practice" element={<ProtectedApp><PracticeHub /></ProtectedApp>} />
      <Route path="/practice/concept/:conceptId" element={<ProtectedApp><GameExperience /></ProtectedApp>} />
      <Route path="/games" element={<ProtectedApp><GamesArcade /></ProtectedApp>} />
      <Route path="/documents/:id" element={<ProtectedApp><KnowledgeExplorer /></ProtectedApp>} />
      <Route path="/concept/:conceptId" element={<ProtectedApp><LearningWorkspace /></ProtectedApp>} />
      <Route path="/quiz/:conceptId" element={<ProtectedApp><GameExperience /></ProtectedApp>} />
      <Route path="/games/:gameType/concept/:conceptId" element={<ProtectedApp><GameExperience /></ProtectedApp>} />
      <Route path="/games/:gameType/:docId/:conceptId/:sessionId" element={<ProtectedApp><GameExperience /></ProtectedApp>} />
      <Route path="/games/:gameType/:docId/:conceptId" element={<ProtectedApp><GameExperience /></ProtectedApp>} />
      <Route path="/profile" element={<ProtectedApp><Profile /></ProtectedApp>} />
    </Routes>
  );
}
