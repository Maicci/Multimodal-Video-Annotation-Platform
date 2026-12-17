import { useState } from "react";
import { errorMessage } from "../../api/errorMessage";
import TranscriptViewer from "./TranscriptViewer";

const stageLabels = [
  ["waveform", "Waveform"],
  ["pose", "Pose"],
  ["gestures", "Gestures"],
  ["facial_expressions", "Facial expressions"],
  ["audio_features", "Acoustic features"],
  ["transcripts", "Transcription"],
] as const;

type AnalysisStage = {
  status: "completed" | "failed" | "skipped" | "unavailable";
  reason: string | null;
  reused: boolean;
};

export type VideoItem = {
  id: string;
  title: string;
  filename: string;
  protocol_group: "shared" | "individual";
  size_bytes: number;
  status: string;
  uploaded_at: string;
  duration: number | null;
  processing_error?: string | null;
  analysis_status?: string | null;
  analysis_error?: string | null;
  analysis_job_id?: string | null;
  analysis_stages?: Partial<Record<typeof stageLabels[number][0], AnalysisStage>> | null;
  transcription_status?: string | null;
  transcription_error?: string | null;
  transcription_job_id?: string | null;
};

type Props = {
  videos: VideoItem[];
  onDelete: (video: VideoItem) => void;
  onView: (id: string) => void;
  onAssign: (id: string) => void;
  canManageProcessing: boolean;
  onRefresh: () => Promise<void>;
};

function AnalysisCell({ video, onRefresh, onTranscript }: {
  video: VideoItem;
  onRefresh: Props["onRefresh"];
  onTranscript: () => void;
}) {
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const transcriptionActive = video.transcription_status === "QUEUED" || video.transcription_status === "RUNNING";
  const hasTranscript = video.transcription_status === "COMPLETED" && Boolean(video.transcription_job_id);
  const canStartAnalysis = !video.analysis_status || video.analysis_status === "FAILED";
  const busy = starting || transcriptionActive || video.status !== "COMPLETED";

  async function startJob(kind: "analysis" | "transcription") {
    setStarting(true);
    setError("");
    const fallback = `Could not start ${kind}.`;
    try {
      const response = await fetch(`${import.meta.env.VITE_API_URL || ""}/api/videos/${video.id}/${kind}`, {
        method: "POST", headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}` },
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        setError(errorMessage(data?.detail, fallback));
      }
      await onRefresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : fallback);
    } finally {
      setStarting(false);
    }
  }
  return (
    <td headers="automatic-analysis">
      <div>{video.analysis_status || "Not started"}</div>
      {video.analysis_error && <p>{video.analysis_error}</p>}
      {video.analysis_stages && (
        <details className="analysis-stages" key={video.analysis_job_id}>
          <summary>Stage details</summary>
          <ul>
            {stageLabels.map(([name, label]) => {
              const stage = video.analysis_stages?.[name];
              return stage && (
                <li key={name}>
                  <strong>{label}</strong> · <span className={stage.status}>{stage.status}</span>
                  {stage.reused && " (reused)"}
                  {stage.reason && <p>{stage.reason}</p>}
                </li>
              );
            })}
          </ul>
        </details>
      )}
      {video.transcription_status && video.transcription_job_id !== video.analysis_job_id && (
        <p>Transcription: {video.transcription_status}</p>
      )}
      {video.transcription_error && <p>{video.transcription_error}</p>}
      {canStartAnalysis && (
        <button type="button" disabled={busy} onClick={() => void startJob("analysis")}>
          {video.analysis_status === "FAILED" ? "Retry analysis" : "Run analysis"}
        </button>
      )}
      {!video.analysis_status && !hasTranscript && (
        <button type="button" disabled={busy} onClick={() => void startJob("transcription")}>
          Transcribe audio
        </button>
      )}
      {hasTranscript && <button type="button" onClick={onTranscript}>View transcript</button>}
      {error && <p role="alert">{error}</p>}
    </td>
  );
}

function StudySet({ video, onRefresh }: { video: VideoItem; onRefresh: Props["onRefresh"] }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function change(group: string) {
    setSaving(true);
    setError("");
    try {
      const response = await fetch(`${import.meta.env.VITE_API_URL || ""}/api/videos/${video.id}/protocol-group`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${localStorage.getItem("access_token")}`, "Content-Type": "application/json" },
        body: JSON.stringify({ protocol_group: group }),
      });
      if (!response.ok) throw new Error(`Could not update study set (${response.status}).`);
      await onRefresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update study set.");
    } finally {
      setSaving(false);
    }
  }
  return <>
    <select aria-label={`Study set for ${video.filename}`} value={video.protocol_group}
      disabled={saving} onChange={(e) => void change(e.target.value)}>
      <option value="individual">Individual</option><option value="shared">Shared</option>
    </select>
    {error && <span role="alert">{error}</span>}
  </>;
}

function VideoList({ videos, onDelete, onView, onAssign, canManageProcessing, onRefresh }: Props) {
  const [transcriptVideo, setTranscriptVideo] = useState<VideoItem | null>(null);
  return (
    <section className="video-list">
      <h2>Video list</h2>

      <div className="video-table-wrapper">
        <table className="video-table">
          <thead>
            <tr>
              <th>Title</th>
              <th>Size</th>
              <th>Video status</th>
              <th>Uploaded</th>
              {canManageProcessing && <th>Study set</th>}
              {canManageProcessing && <th id="automatic-analysis" scope="col">Automatic analysis</th>}
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {videos.length === 0 && (
              <tr>
                <td colSpan={canManageProcessing ? 7 : 5}>No videos uploaded yet.</td>
              </tr>
            )}

            {videos.map((v) => (
              <tr key={v.id}>
                <td>
                  {v.title}
                  {v.filename !== v.title && (
                    <small className="video-filename">{v.filename}</small>
                  )}
                  <small className="video-filename" title={v.id}>ID {v.id.slice(0, 8)}</small>
                </td>
                <td>{(v.size_bytes / 1024 / 1024).toFixed(2)} MB</td>
                <td>
                  <span className={`video-status ${v.status.toLowerCase()}`}>
                    {v.status}
                  </span>
                  {v.processing_error && <p>{v.processing_error}</p>}
                </td>
                <td>{new Date(v.uploaded_at).toLocaleString()}</td>
                {canManageProcessing && <td><StudySet video={v} onRefresh={onRefresh} /></td>}
                {canManageProcessing && (
                  <AnalysisCell video={v} onRefresh={onRefresh} onTranscript={() => setTranscriptVideo(v)} />
                )}
                <td>
                  <button type="button" className="view-button" onClick={() => onView(v.id)} disabled={v.status !== "COMPLETED"}>
                    View
                  </button>{" "}

                    <button
                    type="button"
                    className="view-button"
                    onClick={() => onAssign(v.id)}
                    >
                      Assign
                      </button>{" "}
                  <button
                    type="button"
                    className="view-button delete-button"
                    onClick={() => onDelete(v)}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canManageProcessing && transcriptVideo?.transcription_job_id && (
        <TranscriptViewer video={transcriptVideo} jobId={transcriptVideo.transcription_job_id} onClose={() => setTranscriptVideo(null)} />
      )}
    </section>
  );
}

export default VideoList;
