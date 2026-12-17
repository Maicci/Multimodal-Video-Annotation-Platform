import { useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/errorMessage";
import { STATUS_LABEL, type AnnotationStatus } from "../../types/assignment";
import "../../assets/css/ResearchReports.css";

const api = `${import.meta.env.VITE_API_URL || ""}/api/exports`;
type Option = { id: string; name: string };
type Options = { videos: Option[]; annotators: Option[] };
type Contributor = {
  annotator_id: string; annotator_name: string; annotation_round: number;
  submission_version: number; status: AnnotationStatus; segment_count: number;
};
type Pair = { annotator_a: string; annotator_b: string; annotation_round: number; mean_temporal_overlap: number | null };
type Comparison = Pair & { raw_percentage_agreement: number | null; cohens_kappa: number | null; coverage_note: string | null };
type VideoReport = { video_id: string; source_filename: string; contributors: Contributor[]; comparisons: Comparison[] };
type PairSummary = Pair & { video_count: number; bootstrap_95_ci: [number, number] | null };
type Report = { videos: VideoReport[]; pair_summaries: PairSummary[] };

async function request(path: string, token: string, signal: AbortSignal) {
  const response = await fetch(`${api}/${path}`, { headers: { Authorization: `Bearer ${token}` }, signal });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(errorMessage(body?.detail, `Request failed (${response.status}).`));
  }
  return response;
}

function useReportResource<T>(path: string, token: string, refresh: number) {
  const [result, setResult] = useState<{ path: string; refresh: number; data?: T; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    request(path, token, controller.signal).then((response) => response.json())
      .then((data: T) => {
        if (!controller.signal.aborted) setResult({ path, refresh, data });
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setResult({ path, refresh, error: cause.message || "Request failed." });
      });
    return () => controller.abort();
  }, [path, token, refresh]);
  // While a new selection loads, keep the previous selection's scores out of view.
  return result?.path === path && result.refresh === refresh ? result : undefined;
}

function score(value: number | null) {
  return value == null ? "Unavailable" : value.toFixed(3);
}

function VideoResults({ video, names }: { video: VideoReport; names: Map<string, string> }) {
  return <article className="research-video">
    <h3>{video.source_filename}</h3>
    <small title={video.video_id}>ID {video.video_id.slice(0, 8)}</small>
    {video.contributors.length === 0 ? <p>No matching submissions.</p> :
      <div className="research-table"><table aria-label={`Submissions for ${video.source_filename}`}>
        <thead><tr><th>Annotator</th><th>Round</th><th>Submitted revision</th><th>Review status</th><th>Segments</th></tr></thead>
        <tbody>{video.contributors.map((author) =>
          <tr key={`${author.annotator_id}-${author.annotation_round}`}>
            <th scope="row">{author.annotator_name}</th><td>{author.annotation_round}</td>
            <td>{author.submission_version}</td><td>{STATUS_LABEL[author.status]}</td><td>{author.segment_count}</td>
          </tr>)}</tbody>
      </table></div>}
    {video.comparisons.length === 0 ? <p>Agreement requires two matching submissions from the same study round.</p> :
      <div className="research-table"><table aria-label={`Agreement for ${video.source_filename}`}>
        <thead><tr><th>Annotator pair</th><th>Round</th><th>Temporal overlap</th><th>Frame coverage agreement</th><th>Cohen’s kappa</th></tr></thead>
        <tbody>{video.comparisons.map((pair) =>
          <tr key={`${pair.annotator_a}-${pair.annotator_b}-${pair.annotation_round}`}>
            <th scope="row">{names.get(pair.annotator_a)} / {names.get(pair.annotator_b)}</th>
            <td>{pair.annotation_round}</td><td>{score(pair.mean_temporal_overlap)}</td>
            <td>{pair.raw_percentage_agreement == null ? "Unavailable" : `${pair.raw_percentage_agreement.toFixed(1)}%`}</td>
            <td>{score(pair.cohens_kappa)}{pair.coverage_note && <small>{pair.coverage_note}</small>}</td>
          </tr>)}</tbody>
      </table></div>}
  </article>;
}

function AgreementResults({ report }: { report: Report }) {
  const names = new Map(report.videos.flatMap((video) =>
    video.contributors.map((author) => [author.annotator_id, author.annotator_name] as const)));
  return <>
    <h2>Agreement by video</h2>
    {report.videos.length === 0 && <p>No shared videos match these filters.</p>}
    {report.videos.map((video) => <VideoResults key={video.video_id} video={video} names={names} />)}
    {report.pair_summaries.length > 0 && <section>
      <h2>Agreement across videos</h2>
      <div className="research-table"><table aria-label="Agreement across videos">
        <thead><tr><th>Annotator pair</th><th>Round</th><th>Videos</th><th>Mean temporal overlap</th><th>95% bootstrap interval</th></tr></thead>
        <tbody>{report.pair_summaries.map((pair) =>
          <tr key={`${pair.annotator_a}-${pair.annotator_b}-${pair.annotation_round}`}>
            <th scope="row">{names.get(pair.annotator_a)} / {names.get(pair.annotator_b)}</th>
            <td>{pair.annotation_round}</td><td>{pair.video_count}</td><td>{score(pair.mean_temporal_overlap)}</td>
            <td>{pair.bootstrap_95_ci ? pair.bootstrap_95_ci.map(score).join("–") : "Requires at least two videos"}</td>
          </tr>)}</tbody>
      </table></div>
    </section>}
    <details><summary>How agreement is calculated</summary>
      <p>Temporal overlap ranges from 0 to 1. Each segment’s best match is scored by intersection over union, then both annotators’ averages receive equal weight.</p>
      <p>Frame coverage agreement counts frames both annotators marked or both left unmarked. Cohen’s kappa adjusts that agreement for chance. The scores describe timing and coverage.</p>
      <p>The 95% interval resamples whole videos for each pair and round. Estimates from a small set of videos can vary widely.</p>
    </details>
  </>;
}

export default function ResearchReports({ token, onBack, onSignOut }: {
  token: string; onBack: () => void; onSignOut: () => void;
}) {
  const [filters, setFilters] = useState({ video_id: "", annotator_id: "", protocol_group: "shared", status: "" });
  const [refresh, setRefresh] = useState(0);
  const [downloading, setDownloading] = useState("");
  const [downloadError, setDownloadError] = useState("");
  const downloadRequest = useRef<AbortController | null>(null);
  useEffect(() => () => downloadRequest.current?.abort(), []);

  const query = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== ""));
  const options = useReportResource<Options>("options", token, refresh);
  const report = useReportResource<Report>(`agreement?${query}`, token, refresh);

  function setFilter(key: keyof typeof filters, value: string) {
    setFilters((previous) => ({ ...previous, [key]: value }));
    setDownloadError("");
  }

  async function download(format: "csv" | "json") {
    if (downloadRequest.current) return;
    const controller = new AbortController();
    downloadRequest.current = controller;
    setDownloading(format);
    setDownloadError("");
    try {
      const params = new URLSearchParams(query);
      params.set("revision", "submitted");
      const response = await request(`${format}?${params}`, token, controller.signal);
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = `annotations.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 0);
    } catch (cause) {
      if (!controller.signal.aborted) setDownloadError(cause instanceof Error ? cause.message : "Download failed.");
    } finally {
      downloadRequest.current = null;
      if (!controller.signal.aborted) setDownloading("");
    }
  }

  return <main className="research-reports">
    <nav aria-label="Research navigation"><button onClick={onBack}>Back to dashboard</button><button onClick={onSignOut}>Sign out</button></nav>
    <h1>Research reports</h1>
    <p>Downloads use each annotator’s latest submitted revision. A returned submission stays available while its author revises it.</p>
    <fieldset disabled={Boolean(downloading)}><legend>Filter submissions</legend>
      <div className="research-filters">
        <div><label htmlFor="report-video">Video</label><select id="report-video" value={filters.video_id} onChange={(e) => setFilter("video_id", e.target.value)} disabled={!options?.data}>
          <option value="">All videos</option>{options?.data?.videos.map((v) => <option value={v.id} key={v.id}>{v.name} · {v.id.slice(0, 8)}</option>)}
        </select></div>
        <div><label htmlFor="report-annotator">Annotator</label><select id="report-annotator" value={filters.annotator_id} onChange={(e) => setFilter("annotator_id", e.target.value)} disabled={!options?.data}>
          <option value="">All annotators</option>{options?.data?.annotators.map((a) => <option value={a.id} key={a.id}>{a.name}</option>)}
        </select></div>
        <div><label htmlFor="report-protocol">Protocol group</label><select id="report-protocol" value={filters.protocol_group} onChange={(e) => setFilter("protocol_group", e.target.value)}>
          <option value="">All groups</option><option value="shared">Shared</option><option value="individual">Individual</option>
        </select></div>
        <div><label htmlFor="report-status">Status</label><select id="report-status" value={filters.status} onChange={(e) => setFilter("status", e.target.value)}>
          <option value="">All statuses</option>{Object.entries(STATUS_LABEL).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select></div>
      </div>
    </fieldset>
    {options?.error && <p role="alert">Could not load filter options. {options.error}</p>}
    <div className="research-actions">
      <button onClick={() => setRefresh((n) => n + 1)}>Refresh report</button>
      <button disabled={Boolean(downloading)} onClick={() => void download("csv")}>Download CSV</button>
      <button disabled={Boolean(downloading)} onClick={() => void download("json")}>Download JSON</button>
    </div>
    {downloading && <p role="status">Preparing {downloading.toUpperCase()} download…</p>}
    {downloadError && <p role="alert">Could not download annotations. {downloadError}</p>}
    {filters.protocol_group === "" && <p>Downloads include both protocol groups. Agreement uses shared videos.</p>}
    {report?.error && <p role="alert">Could not load agreement. {report.error}</p>}
    {!report && <p role="status">Loading agreement…</p>}
    {filters.protocol_group === "individual" ? <p>Individual videos are eligible for download. Agreement is calculated on shared videos.</p> :
      report?.data && <AgreementResults report={report.data} />}
  </main>;
}
