import { useEffect, useMemo, useRef, useState } from "react";
import "../../assets/css/VideoViewer.css";
import FrameTimeline from "./FrameTimelines";
import ReviewHistory, { type ReviewEvent } from "./ReviewHistory";

type Props = { videoId: string; onDirtyChange: (dirty: boolean) => void };

type SegmentInput = {
  start_frame?: number;
  end_frame?: number;
  version?: number;
  title: string;
  start_time: number;
  end_time: number;
  description: string;
  audio_description: string;
};

type Segment = SegmentInput & { id: string; video_id: string; author_id: string };

type AnnotationSession = {
  status: string;
  workflow_version: number;
  review_history: ReviewEvent[];
  segments: Segment[];
  summary: { summary: string; version: number } | null;
};

const API_URL = import.meta.env.VITE_API_URL || "";

function frameAtTime(boundaries: number[], time: number) {
  let low = 0;
  let high = boundaries.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (boundaries[middle] <= time) low = middle + 1;
    else high = middle;
  }
  return Math.max(0, Math.min(low - 1, boundaries.length - 2));
}

function VideoViewer({ videoId, onDirtyChange }: Props) {
  const resumePlayback = useRef(false);
  const playbackPosition = useRef(0);
  const [waveform, setWaveform] = useState<{ duration: number; status: string; peaks: number[] } | null>(null);
  const [waveformError, setWaveformError] = useState("");
  const [boundaries, setBoundaries] = useState<number[]>([]);
  const [timelineError, setTimelineError] = useState(false);
  const [timelineAttempt, setTimelineAttempt] = useState(0);
  const [mediaToken, setMediaToken] = useState("");
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const currentFrame = frameAtTime(boundaries, currentTime);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<SegmentInput>({
    title: "", start_time: 0, end_time: 0, description: "", audio_description: "",
  });
  const [sessionStatus, setSessionStatus] = useState("unassigned");
  const [sessionLoaded, setSessionLoaded] = useState(false);
  const [workflowVersion, setWorkflowVersion] = useState(0);
  const [reviewHistory, setReviewHistory] = useState<ReviewEvent[]>([]);
  const [workflowBusy, setWorkflowBusy] = useState(false);
  const [workflowMessage, setWorkflowMessage] = useState("");
  const [skipReason, setSkipReason] = useState("");
  const readOnly = !sessionLoaded || ["submitted", "approved"].includes(sessionStatus);
  const [completionMessage, setCompletionMessage] = useState("");
  const [dirty, setDirty] = useState(false);
  const [savedSummary, setSavedSummary] = useState("");
  const [summaryVersion, setSummaryVersion] = useState(0);
  const [summary, setSummary] = useState("");
  const [summaryStatus, setSummaryStatus] = useState("");
  const [sessionError, setSessionError] = useState(false);
  const [sessionAttempt, setSessionAttempt] = useState(0);
  const [summarySaving, setSummarySaving] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const segmentLocked = readOnly || workflowBusy || saving || deleting || boundaries.length < 2;
  const unsaved = dirty || summary !== savedSummary;
  const workflowLocked = readOnly || workflowBusy || unsaved || saving || summarySaving || deleting;
  const describedCount = useMemo(() => segments.filter(
    segment => segment.description.trim() && segment.audio_description.trim()
  ).length, [segments]);

  useEffect(() => {
    onDirtyChange(unsaved);
    const warn = (event: BeforeUnloadEvent) => {
      if (unsaved) { event.preventDefault(); event.returnValue = ""; }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved, onDirtyChange]);

  function nearestFrame(time: number) {
    if (boundaries.length < 2) return 0;
    const left = frameAtTime(boundaries, time);
    // Match the API's midpoint calculation at ffprobe's microsecond precision.
    const midpoint = (Math.round(boundaries[left] * 1_000_000)
      + Math.round(boundaries[left + 1] * 1_000_000)) / 2_000_000;
    return time <= midpoint ? left : left + 1;
  }

  function updateDraft(patch: Partial<SegmentInput>) {
    if (readOnly || workflowBusy) return;
    if (boundaries.length) {
      if (patch.start_time !== undefined) { patch.start_frame = nearestFrame(patch.start_time); patch.start_time = boundaries[patch.start_frame]; }
      if (patch.end_time !== undefined) { patch.end_frame = nearestFrame(patch.end_time); patch.end_time = boundaries[patch.end_frame]; }
    }
    setDraft((current) => ({ ...current, ...patch }));
    setDirty(true);
    setMessage("Unsaved changes");
    setCompletionMessage("");
  }

  // The session endpoint reads the saved annotations and workflow state together.
  // A failed load must not present an empty, editable draft.
  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_URL}/api/videos/${videoId}/annotation-session`, {
      headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` },
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]),
    }).then(async response => {
      if (!response.ok) throw new Error("Annotation session unavailable");
      const session: AnnotationSession = await response.json();
      if (controller.signal.aborted) return;
      if (!Array.isArray(session.segments) || !Array.isArray(session.review_history)) {
        throw new Error("Incomplete annotation session");
      }
      setSessionStatus(session.status);
      setWorkflowVersion(session.workflow_version);
      setReviewHistory(session.review_history);
      setSegments(session.segments);
      if (session.segments.length) {
        setSelectedId(session.segments[0].id);
        setDraft(session.segments[0]);
      }
      setSummary(session.summary?.summary ?? "");
      setSavedSummary(session.summary?.summary ?? "");
      setSummaryVersion(session.summary?.version ?? 0);
      setSessionLoaded(true);
    }).catch(() => { if (!controller.signal.aborted) setSessionError(true); });
    return () => controller.abort();
  }, [videoId, sessionAttempt]);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_URL}/api/videos/${videoId}/timeline`, {
      headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` },
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]),
    }).then(async response => {
      if (!response.ok) throw new Error("Timeline unavailable");
      const { boundaries } = await response.json();
      if (!Array.isArray(boundaries) || boundaries.length < 2 ||
          boundaries.some((time, index) => !Number.isFinite(time) || (index > 0 && time <= boundaries[index - 1]))) {
        throw new Error("Invalid frame timings");
      }
      if (!controller.signal.aborted) setBoundaries(boundaries);
    }).catch(() => { if (!controller.signal.aborted) setTimelineError(true); });
    return () => controller.abort();
  }, [videoId, timelineAttempt]);

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_URL}/api/videos/${videoId}/waveform`, {
      headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` }, signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) throw new Error("Waveform could not be loaded.");
      setWaveform(await response.json());
    }).catch((cause) => { if (!controller.signal.aborted) setWaveformError(cause.message); });
    async function refreshPlaybackToken() {
      try {
        const response = await fetch(`${API_URL}/api/videos/${videoId}/media-token`, {
          method: "POST",
          headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` },
          signal: controller.signal,
        });
        if (!response.ok) throw new Error("You cannot access this video. Sign in again or check your assignment.");
        const data = await response.json();
        resumePlayback.current = Boolean(videoRef.current && !videoRef.current.paused);
        setMediaToken(data.token);
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Cannot load video.");
      }
    }
    void refreshPlaybackToken();
    const timer = window.setInterval(() => void refreshPlaybackToken(), 240000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [videoId]);

  // Native timeupdate events can be about 250 ms apart. Follow the media clock
  // on each paint while playing; retain timeupdate for paused seeks/background tabs.
  useEffect(() => {
    if (!isPlaying) return;
    let animation: number;
    function updatePlayhead() {
      const player = videoRef.current;
      if (player) {
        setCurrentTime(player.currentTime);
        playbackPosition.current = player.currentTime;
      }
      animation = window.requestAnimationFrame(updatePlayhead);
    }
    animation = window.requestAnimationFrame(updatePlayhead);
    return () => window.cancelAnimationFrame(animation);
  }, [isPlaying]);

  function handleTimeUpdate() {
    if (!videoRef.current || videoRef.current.readyState < 1) return;
    const time = videoRef.current.currentTime;
    setCurrentTime(time);
    playbackPosition.current = time;
  }

  function handleTimelineChange(time: number) {
    if (!videoRef.current) return;
    videoRef.current.currentTime = time;
    setCurrentTime(time);
    playbackPosition.current = time;
  }

  function stepFrame(direction: -1 | 1) {
    const next = currentFrame + direction;
    if (next < 0 || next >= boundaries.length - 1) return;
    videoRef.current?.pause();
    handleTimelineChange(boundaries[next]);
  }

  function togglePlayback() {
    if (!videoRef.current) return;
    if (videoRef.current.paused) {
      void videoRef.current.play();
      setIsPlaying(true);
    } else {
      videoRef.current.pause();
      setIsPlaying(false);
    }
  }

  function newSegment(discardConfirmed = false) {
    if (dirty && !discardConfirmed && !window.confirm("Discard unsaved segment changes?")) return;
    setDirty(false);
    const start = Math.min(currentTime, Math.max(0, duration - 0.1));
    setSelectedId(null);
    setDraft({
      title: "",
      start_time: Number(start.toFixed(2)),
      end_time: Math.min(duration, Number((start + 5).toFixed(2))),
      description: "",
      audio_description: "",
    });
    setError("");
    setMessage("");
  }

  function selectSegment(segment: Segment, discardConfirmed = false) {
    if (dirty && !discardConfirmed && !window.confirm("Discard unsaved segment changes?")) return;
    setDirty(false);
    setSelectedId(segment.id);
    setDraft(segment);
    setError("");
    setMessage("");
    handleTimelineChange(segment.start_time);
  }

  async function saveSegment() {
    if (readOnly || workflowBusy) return;
    const payload = { ...draft, title: draft.title.trim() };
    if (!payload.title || payload.start_time < 0 ||
        payload.end_time <= payload.start_time || payload.end_time > duration) {
      setError("Enter a title and a valid time range within the video.");
      return;
    }
    const token = localStorage.getItem("access_token");
    if (!token) {
      setError("Sign in again to save this segment.");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      const response = await fetch(
        `${API_URL}/api/videos/${videoId}/segments${selectedId ? `/${selectedId}` : ""}`,
        {
          method: selectedId ? "PUT" : "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify(payload),
        },
      );
      if (!response.ok) {
        const body = await response.json();
        throw new Error(typeof body.detail === "string" ? body.detail : `Save failed (${response.status}).`);
      }
      const saved: Segment = await response.json();
      setSegments((previous) => [...previous.filter((item) => item.id !== saved.id), saved]
        .sort((a, b) => a.start_time - b.start_time));
      setSelectedId(saved.id);
      setDraft(saved);
      setDirty(false);
      if (sessionStatus !== "unassigned" && sessionStatus !== "returned") setSessionStatus("in_progress");
      setCompletionMessage("");
      setMessage("Segment saved.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save segment.");
    } finally {
      setSaving(false);
    }
  }

  async function deleteSelectedSegment() {
    if (readOnly || workflowBusy) return;
    if (!selectedId || !window.confirm(`Delete segment "${draft.title}"?`)) return;
    const token = localStorage.getItem("access_token");
    if (!token) {
      setError("Sign in again to delete this segment.");
      return;
    }
    setDeleting(true);
    setError("");
    setMessage("");
    try {
      const response = await fetch(
        `${API_URL}/api/videos/${videoId}/segments/${selectedId}?version=${draft.version || 1}`,
        { method: "DELETE", headers: { Authorization: `Bearer ${token}` } },
      );
      if (!response.ok) throw new Error(response.status === 409 ? "This segment changed in another session. Reload before deleting." : `Could not delete segment (${response.status}).`);
      setDirty(false);
      if (sessionStatus !== "unassigned" && sessionStatus !== "returned") setSessionStatus("in_progress");
      setCompletionMessage("");
      const remaining = segments.filter((item) => item.id !== selectedId);
      setSegments(remaining);
      if (remaining.length > 0) {
        selectSegment(remaining[0], true);
      } else {
        newSegment(true);
      }
      setMessage("Segment deleted.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not delete segment.");
    } finally {
      setDeleting(false);
    }
  }

  async function completeAnnotation() {
    if (workflowLocked) return;
    setWorkflowBusy(true);
    try {
      const response = await fetch(`${API_URL}/api/videos/${videoId}/annotation-session/complete`, {
        method: "POST", headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not complete annotation.");
      setSessionStatus("completed");
      setCompletionMessage("Annotation completed.");
    } catch (cause) { setCompletionMessage(cause instanceof Error ? cause.message : "Could not complete annotation."); }
    finally { setWorkflowBusy(false); }
  }

  async function saveSummary() {
    if (readOnly || workflowBusy) return;
    const token = localStorage.getItem("access_token");
    if (!token) {
      setSummaryStatus("Sign in again to save the summary.");
      return;
    }
    setSummarySaving(true);
    setSummaryStatus("");
    try {
      const response = await fetch(`${API_URL}/api/videos/${videoId}/summary`, {
        method: "PUT",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ summary, version: summaryVersion }),
      });
      if (!response.ok) throw new Error(response.status === 409
        ? "This summary changed in another session. Copy your text before reloading."
        : `Could not save summary (${response.status}).`);
      const saved = await response.json();
      setSummaryVersion(saved.version);
      setSavedSummary(saved.summary);
      if (sessionStatus !== "unassigned" && sessionStatus !== "returned") setSessionStatus("in_progress");
      setCompletionMessage("");
      setSummaryStatus("Summary saved.");
    } catch (cause) {
      setSummaryStatus(cause instanceof Error ? cause.message : "Could not save summary.");
    } finally {
      setSummarySaving(false);
    }
  }

  async function workflowAction(action: "submit" | "resubmit" | "skip") {
    if (workflowLocked) return;
    if (action !== "skip" && !window.confirm("Submit this saved annotation for review? Editing will be locked until a reviewer returns it.")) return;
    setWorkflowBusy(true);
    setWorkflowMessage("");
    try {
      const response = await fetch(`${API_URL}/api/videos/${videoId}/annotation-session/${action}`, {
        method: "POST",
        headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}`, "Content-Type": "application/json" },
        body: JSON.stringify({ expected_version: workflowVersion, comment: action === "skip" ? skipReason : "" }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not update annotation status.");
      setSessionStatus(data.status);
      setWorkflowVersion(data.workflow_version);
      setReviewHistory(data.review_history);
      setCompletionMessage("");
      setWorkflowMessage(action === "skip" ? "Work skipped. Your saved annotations are kept; save an edit to resume this assignment." : "Submitted for review.");
    } catch (cause) { setWorkflowMessage(cause instanceof Error ? cause.message : "Could not update annotation status."); }
    finally { setWorkflowBusy(false); }
  }

  // One gain for the whole clip keeps relative loudness intact. Limit the gain
  // so near-silent noise does not become a full-height waveform.
  const waveformMaximum = waveform?.peaks.reduce((maximum, peak) => Math.max(maximum, peak), 0) || 0;
  const waveformGain = waveformMaximum > 0 ? Math.min(50, 1 / waveformMaximum) : 1;

  return (
    <section className="annotation-workspace">
      {sessionError ? <p role="alert">
        Could not load your saved annotations. Editing is disabled.
        {" "}<button type="button" onClick={() => { setSessionError(false); setSessionAttempt(n => n + 1); }}>Retry annotations</button>
      </p> : !sessionLoaded && <p>Loading saved annotations…</p>}
      <nav className="workspace-links" aria-label="Annotation sections">
        <a href="#segment-editor">Segment details</a>
        <a href="#whole-summary">Whole-video summary</a>
        {sessionStatus !== "unassigned" && <a href="#annotation-progress">Progress and submission</a>}
      </nav>
      {sessionLoaded && ["submitted", "approved", "returned", "skipped"].includes(sessionStatus) && <section aria-label="Review status">
        <h2>{sessionStatus === "returned" ? "Returned for changes" : sessionStatus[0].toUpperCase() + sessionStatus.slice(1)}</h2>
        {readOnly && <p>This annotation is read-only.{sessionStatus === "submitted" ? " Waiting for a reviewer. Refresh to check for feedback." : " Your work has been approved."}</p>}
        {sessionStatus === "returned" && <p>Read the feedback below, save your changes, then resubmit.</p>}
        {sessionStatus === "skipped" && <p>Your saved work is kept. Edit and save to resume this assignment.</p>}
        <ReviewHistory events={reviewHistory} />
      </section>}
      <div className="top-row">
        <div className="video-panel">
          <video
            ref={videoRef}
            className="video-player"
            onTimeUpdate={handleTimeUpdate}
            src={mediaToken ? `${API_URL}/api/videos/${videoId}/stream?media_token=${encodeURIComponent(mediaToken)}` : undefined}
            onLoadedMetadata={() => {
              setDuration(videoRef.current?.duration || 0);
              if (videoRef.current) {
                videoRef.current.currentTime = playbackPosition.current;
                if (resumePlayback.current) void videoRef.current.play();
              }
            }}
            onPlay={() => setIsPlaying(true)}
            onPause={() => setIsPlaying(false)}
          >

          </video>
          <div className="video-controls">
            <button type="button" onClick={togglePlayback}>{isPlaying ? "Pause" : "Play"}</button>
            <button type="button" disabled={!duration || currentFrame === 0} onClick={() => stepFrame(-1)}>Previous frame</button>
            <button type="button" disabled={!duration || currentFrame >= boundaries.length - 2} onClick={() => stepFrame(1)}>Next frame</button>
            <span>{currentTime.toFixed(2)} s</span>
            {boundaries.length > 0 && <span>Frame {currentFrame}</span>}
          </div>
          {timelineError ? <p role="alert">
            Frame timings are unavailable. Retry to edit segments.
            {" "}<button type="button" onClick={() => { setTimelineError(false); setTimelineAttempt(n => n + 1); }}>Retry frame timings</button>
          </p> : !boundaries.length && <p>Loading frame timings…</p>}
        </div>
        <aside className="segments-panel">
          <div className="segments-header">
            <h2>Segments</h2>
            <button type="button" onClick={() => newSegment()} disabled={segmentLocked || duration <= 0}>+ New segment</button>
          </div>
          {sessionLoaded && segments.length === 0 && <p>No saved segments yet.</p>}
          {segments.map((segment) => (
            <button
              key={segment.id}
              type="button"
              className={`segment-item ${selectedId === segment.id ? "active" : ""}`}
              aria-current={selectedId === segment.id ? "true" : undefined}
              disabled={saving || deleting}
              onClick={() => selectSegment(segment)}
            >
              <strong>{segment.start_time.toFixed(2)} – {segment.end_time.toFixed(2)} s</strong>
              <span>{segment.title}</span>
            </button>
          ))}
        </aside>
      </div>

      <FrameTimeline
        videoId={videoId}
        mediaToken={mediaToken}
        currentTime={currentTime}
        duration={duration}
        onTimeChange={handleTimelineChange}
        selection={draft.end_time > draft.start_time
          ? { start: draft.start_time, end: draft.end_time }
          : null}
        selectionEditable={!segmentLocked}
        onSelectionChange={(start_time, end_time) => {
          if (!segmentLocked) updateDraft({ start_time, end_time });
        }}
      />
      <section aria-label="Audio waveform">
        <h2>Audio waveform</h2>
        {waveformError && <p role="alert">{waveformError}</p>}
        {!waveform && !waveformError && <p>Loading waveform…</p>}
        {waveform?.status === "no_audio" && <p>This video has no audio track.</p>}
        {waveform && waveform.peaks.length > 0 && <>
          <svg viewBox="0 0 1000 100" preserveAspectRatio="none" width="100%" height="120" role="img" aria-label="Waveform with segment selection and playback position"
            style={{ touchAction: "none", cursor: "ew-resize" }}
            onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); const box = event.currentTarget.getBoundingClientRect(); handleTimelineChange(Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * waveform.duration); }}
            onPointerMove={(event) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) { const box = event.currentTarget.getBoundingClientRect(); handleTimelineChange(Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)) * waveform.duration); } }}
            onPointerUp={(event) => { if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); }}>
            <rect width="1000" height="100" fill="#222733" />
            <rect x={draft.start_time / waveform.duration * 1000} width={Math.max(0, (draft.end_time - draft.start_time) / waveform.duration * 1000)} height="100" fill="#345b91" />
            <line x1="0" x2="1000" y1="50" y2="50" stroke="#617386" vectorEffect="non-scaling-stroke" />
            <path d={waveform.peaks.map((peak, i) => {
              const amplitude = Math.min(1, peak * waveformGain) * 44;
              return `M${(i + 0.5) / waveform.peaks.length * 1000},${50 - amplitude}v${amplitude * 2}`;
            }).join(" ")} stroke="#a8d8ff" vectorEffect="non-scaling-stroke" />
            <line x1={currentTime / waveform.duration * 1000} x2={currentTime / waveform.duration * 1000} y1="0" y2="100" stroke="white" strokeWidth="2" vectorEffect="non-scaling-stroke" />
          </svg>
          <small>Waveform height is scaled for visibility. Audio volume is unchanged.</small>
          <label className="waveform-seek">Seek audio waveform<input type="range" min="0" max={waveform.duration} step="0.01" value={currentTime} onChange={(event) => handleTimelineChange(Number(event.target.value))} /></label>
        </>}
      </section>
      {!segmentLocked && <p className="timeline-hint">
        Drag the start and end handles or focus a handle and use the left and right arrow keys.
        Times snap to the nearest frame boundary. The end frame is excluded.
      </p>}

      <section className="annotation-details" id="segment-editor" tabIndex={-1}>
        <h2>{readOnly ? "Segment details" : selectedId ? "Edit segment" : "New segment"}</h2>
        <fieldset className="annotation-fields" disabled={segmentLocked}>
          <label>Title
            <input
              value={draft.title}
              maxLength={120}
              onChange={(event) => updateDraft({ title: event.target.value })}
              placeholder="What happens in this segment?"
            />
          </label>
          <div className="time-row">
            <label>Start (seconds)
              <input type="number" min="0" max={duration} step="0.01" value={draft.start_time}
                onChange={(event) => updateDraft({ start_time: Number(event.target.value) })} />
            </label>
            <label>End (seconds)
              <input type="number" min="0" max={duration} step="0.01" value={draft.end_time}
                onChange={(event) => updateDraft({ end_time: Number(event.target.value) })} />
            </label>
          </div>
          {boundaries.length > 0 && <div className="time-row">
            <label>Start frame (inclusive)
              <input type="number" min="0" max={boundaries.length - 2} value={nearestFrame(draft.start_time)}
                onChange={(event) => { const frame = Number(event.target.value); if (Number.isInteger(frame) && frame >= 0 && frame < boundaries.length - 1) updateDraft({ start_time: boundaries[frame] }); }} />
            </label>
            <label>End frame (exclusive)
              <input type="number" min="1" max={boundaries.length - 1} value={nearestFrame(draft.end_time)}
                onChange={(event) => { const frame = Number(event.target.value); if (Number.isInteger(frame) && frame > 0 && frame < boundaries.length) updateDraft({ end_time: boundaries[frame] }); }} />
            </label>
          </div>}
          <label>Video description
            <textarea value={draft.description} maxLength={10000}
              onChange={(event) => updateDraft({ description: event.target.value })}
              placeholder="Describe what is visible in the segment." />
          </label>
          <label>Audio description
            <textarea value={draft.audio_description} maxLength={10000}
              onChange={(event) => updateDraft({ audio_description: event.target.value })}
              placeholder="Describe speech, sounds, and other audio in the segment." />
          </label>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {message && <p role="status">{message}</p>}
        <div className="segment-actions">
          <button type="button" onClick={saveSegment} disabled={segmentLocked || duration <= 0}>
            {saving ? "Saving…" : "Save segment"}
          </button>
          {selectedId && (
            <button type="button" onClick={deleteSelectedSegment} disabled={segmentLocked}>
              {deleting ? "Deleting…" : "Delete segment"}
            </button>
          )}
        </div>
      </section>
      <section className="annotation-details" id="whole-summary" tabIndex={-1}>
        <h2>Whole-video summary</h2>
        <label>Video summary
          <textarea value={summary} maxLength={20000} disabled={readOnly || workflowBusy || summarySaving}
            onChange={(event) => {
              setSummary(event.target.value);
              setSummaryStatus(event.target.value === savedSummary ? "" : "Unsaved changes");
              setCompletionMessage("");
            }}
            placeholder="Summarize the video as a whole." />
        </label>
        {summaryStatus && <p role="status">{summaryStatus}</p>}
        <button type="button" onClick={saveSummary} disabled={readOnly || workflowBusy || summarySaving}>
          {summarySaving ? "Saving…" : "Save summary"}
        </button>
      </section>
      {sessionStatus !== "unassigned" && <section className="annotation-progress" id="annotation-progress" tabIndex={-1} aria-label="Annotation progress">
        <p>Annotation: {sessionStatus.replaceAll("_", " ")}</p>
        <p>{describedCount} of {segments.length} saved segments with both descriptions · {savedSummary.trim() ? "Summary saved" : "Summary missing"}</p>
        {unsaved && <p>Save your {dirty && summary !== savedSummary ? "segment and summary" : dirty ? "segment" : "summary"} changes before continuing.</p>}
        {["not_started", "in_progress", "completed"].includes(sessionStatus) && <p>Mark complete records your progress. Use Submit for review to send your work.</p>}
        {["not_started", "in_progress", "completed"].includes(sessionStatus) && <button type="button" disabled={workflowLocked || sessionStatus === "completed"} onClick={completeAnnotation}>Mark complete</button>}
        {completionMessage && <p role="status">{completionMessage}</p>}
        {sessionLoaded && !readOnly && sessionStatus !== "skipped" && <>
          <p>Submission requires a saved summary and at least one segment. Each segment needs both descriptions. Editing locks until a reviewer returns your work.</p>
          <button type="button" disabled={workflowLocked} onClick={() => void workflowAction(sessionStatus === "returned" ? "resubmit" : "submit")}>
            {workflowBusy ? "Updating…" : sessionStatus === "returned" ? "Resubmit for review" : "Submit for review"}
          </button>
          <label>Reason for skipping (optional)<input maxLength={10000} value={skipReason} disabled={workflowBusy} onChange={(event) => setSkipReason(event.target.value)} /></label>
          <button type="button" disabled={workflowLocked} onClick={() => void workflowAction("skip")}>Skip for now</button>
        </>}
        {workflowMessage && <p role="status">{workflowMessage}</p>}
        {!["submitted", "approved", "returned", "skipped"].includes(sessionStatus) && <ReviewHistory events={reviewHistory} />}
      </section>}
    </section>
  );
}

export default VideoViewer;
