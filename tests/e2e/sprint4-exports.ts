import assert from 'node:assert/strict';

type Range = { start_frame: number; end_frame: number; start_time: number; end_time: number };
type SavedSegment = Range & { id: string; title: string; description: string; audio_description: string };
type Submission = {
  video_id: string; author_id: string; author_name: string; status: string; submission_version: number;
  summary: string; summary_version?: number; segments: SavedSegment[];
};
type ExportedSegment = Range & { id: string; title: string; video_description: string; audio_description: string };
type Contributor = {
  annotator_id: string; annotator_name: string; annotation_round: number; submission_version: number;
  status: string; segments: ExportedSegment[]; video_summaries: {summary: string; version: number | null}[];
};
type Comparison = {
  annotator_a: string; annotator_b: string; annotation_round: number;
  submission_version_a: number; submission_version_b: number; segment_count_a: number; segment_count_b: number;
  mean_temporal_overlap: number; raw_percentage_agreement: number; cohens_kappa: number;
};
type TimedWindow = {
  start_seconds: number; end_seconds: number; start_frame: number; end_frame: number; values: Record<string, number>;
};
type SpeechSegment = {start_seconds: number; end_seconds: number; text: string};
type SummaryMethod = {
  status: string; method: string; model: string; provider: string; configuration: object; summary: string | null;
  error?: string; source_segments?: {index: number; start_seconds: number; end_seconds: number}[];
};
type Automatic = {
  multimodal: {
    video_id: string; processing: {status: string; partial: boolean; errors: string[]; stage_summary: Record<string, string>};
    pose: {status: string; error?: string}; facial_expressions: {status: string; error?: string};
    transcripts: {status: string; model: string; language: string; segments: SpeechSegment[]};
    audio_features: {status: string; feature_set: string; feature_level: string; aggregation: string; windows: TimedWindow[]};
  };
  automatic_summary: {
    type: string; source_job_id: string; source_job_type: string; source_model: string; source_language: string;
    traditional: SummaryMethod; traditional_abstractive: SummaryMethod; llm: SummaryMethod; llm_extractive: SummaryMethod;
  };
};
type ExportVideo = {
  id: string; source_filename: string; protocol_group: string; is_vfr: boolean; duration_seconds: number;
  frame_count: number; human_annotations: Contributor[]; automatic_outputs: Automatic;
};
type Inputs = {
  csvText: string; jsonText: string; videoId: string; submissions: Submission[]; boundaries: number[];
  agreement: {video_id: string; protocol_group: string; comparisons: Comparison[]};
};

function close(actual: number, expected: number, label: string) {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= 1e-6,
    `${label}: expected ${expected}, got ${actual}`);
}

function csvRecords(text: string): Record<string, string>[] {
  const rows: string[][] = [];
  let row: string[] = [], field = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch !== '"') field += ch;
      else if (text[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (ch === '"') {
      assert.equal(field, '', 'opening CSV quote must start a field');
      quoted = true;
    } else if (ch === ',') {
      row.push(field); field = '';
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++;
      row.push(field); rows.push(row); row = []; field = '';
    } else field += ch;
  }
  assert.equal(quoted, false, 'unterminated quoted CSV field');
  if (field || row.length) rows.push([...row, field]);
  const [header, ...data] = rows;
  assert.ok(header);
  assert.deepEqual(header, [
    'video_id', 'source_filename', 'annotator_id', 'annotator_name', 'segment_id', 'segment_title',
    'start_frame', 'end_frame', 'start_time', 'end_time', 'video_description', 'audio_description',
    'protocol_group', 'annotation_round', 'submission_version', 'status',
  ]);
  return data.map((record) => {
    assert.equal(record.length, header.length);
    return Object.fromEntries(header.map((key, index) => [key, record[index]]));
  });
}

function agreementScores(a: ExportedSegment[], b: ExportedSegment[], frameCount: number) {
  function best(source: ExportedSegment[], target: ExportedSegment[]) {
    return source.reduce((sum, s) => sum + Math.max(...target.map(t => {
      const intersection = Math.max(0, Math.min(s.end_time, t.end_time) - Math.max(s.start_time, t.start_time));
      const union = (s.end_time - s.start_time) + (t.end_time - t.start_time) - intersection;
      return intersection / union;
    })), 0) / source.length;
  }
  // Enumerate the displayed frames directly, independently of the server's interval-counting algorithm.
  let markedA = 0, markedB = 0, matching = 0;
  for (let frame = 0; frame < frameCount; frame++) {
    const left = a.some(s => s.start_frame <= frame && frame < s.end_frame);
    const right = b.some(s => s.start_frame <= frame && frame < s.end_frame);
    markedA += Number(left); markedB += Number(right); matching += Number(left === right);
  }
  const pa = markedA / frameCount, pb = markedB / frameCount;
  const chance = pa * pb + (1 - pa) * (1 - pb);
  const observed = matching / frameCount;
  assert.ok(chance < 1, 'pilot must allow a defined kappa');
  return {
    temporalOverlap: (best(a, b) + best(b, a)) / 2,
    rawFrameAgreementPercent: 100 * observed,
    cohensKappa: (observed - chance) / (1 - chance),
  };
}

function checkAcoustics(video: ExportVideo, boundaries: number[]) {
  const features = video.automatic_outputs.multimodal.audio_features;
  assert.equal(features.status, 'completed');
  assert.equal(features.feature_set, 'eGeMAPSv02');
  assert.equal(features.feature_level, 'low_level_descriptors');
  assert.equal(features.aggregation, 'mean');
  const windows = features.windows;
  assert.ok(windows.length > 1);
  let edge = 0;
  for (const w of windows) {
    close(w.start_seconds, edge, 'contiguous acoustic window');
    assert.ok(w.end_seconds > w.start_seconds);
    const frames = boundaries.slice(0, -1).map((start, i) => ({start, end: boundaries[i + 1], i}))
      .filter(f => f.start < w.end_seconds && f.end > w.start_seconds);
    assert.ok(frames.length > 0);
    assert.equal(w.start_frame, frames[0].i);
    assert.equal(w.end_frame, frames[frames.length - 1].i + 1);
    assert.equal(Object.keys(w.values).length, 25);
    assert.ok(Object.values(w.values).every(Number.isFinite));
    edge = w.end_seconds;
  }
  close(edge, boundaries[boundaries.length - 1], 'final acoustic window');
  const selected = video.human_annotations.map(author => author.segments.flatMap(s => {
    const byTime = windows.filter(w => w.start_seconds < s.end_time && w.end_seconds > s.start_time);
    const byFrame = windows.filter(w => w.start_frame < s.end_frame && w.end_frame > s.start_frame);
    assert.deepEqual(byFrame.map(w => w.start_seconds), byTime.map(w => w.start_seconds));
    assert.ok(byTime.length > 0);
    return byTime;
  }));
  const quietAuthor = selected.findIndex(windows => windows.some(w => w.start_seconds === 0));
  const toneAuthor = selected.findIndex((windows, i) => i !== quietAuthor && windows.some(w => w.start_seconds === 6));
  assert.ok(quietAuthor >= 0 && toneAuthor >= 0, 'independent human intervals must cover early silence and the late tone');
  const quiet = selected[quietAuthor].find(w => w.start_seconds === 0)!.values.Loudness_sma3;
  const tone = selected[toneAuthor].find(w => w.start_seconds === 6)!.values.Loudness_sma3;
  assert.ok(Number.isFinite(quiet) && Number.isFinite(tone) && tone > quiet, 'the 660 Hz tone must be louder than silence');
  return {windowCount: windows.length, descriptorsPerWindow: 25, silenceLoudness: quiet, toneLoudness: tone};
}

function checkAutomatic(video: ExportVideo) {
  const {multimodal, automatic_summary: bundle} = video.automatic_outputs;
  assert.equal(multimodal.video_id, video.id);
  assert.equal(multimodal.processing.partial, true);
  assert.equal(multimodal.processing.status, 'Failed');
  assert.ok(multimodal.processing.errors.length > 0);
  const failedStages = (['pose', 'facial_expressions'] as const).filter(stage => multimodal[stage].status === 'failed');
  assert.deepEqual(failedStages, ['facial_expressions'], 'the controlled face extraction failure must be retained');
  for (const stage of failedStages) {
    assert.equal(multimodal.processing.stage_summary[stage], 'failed');
    assert.ok(multimodal[stage].error);
  }
  const speech = multimodal.transcripts;
  assert.equal(speech.status, 'completed');
  assert.ok(speech.segments.some(segment => segment.text.trim()));
  assert.equal(bundle.type, 'whole_video_automatic_summary');
  assert.equal(bundle.source_job_type, 'multimodal');
  assert.match(bundle.source_job_id, /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i);
  assert.equal(bundle.source_model, speech.model);
  assert.equal(bundle.source_language, speech.language);
  assert.equal(bundle.traditional.status, 'completed');
  assert.equal(bundle.traditional_abstractive.status, 'completed');
  assert.ok(bundle.traditional_abstractive.summary?.trim());
  const refs = bundle.traditional.source_segments;
  assert.ok(refs && refs.length > 0);
  const sourceText = refs.map(ref => {
    const original = speech.segments[ref.index];
    assert.ok(original);
    close(ref.start_seconds, original.start_seconds, 'traditional quote start');
    close(ref.end_seconds, original.end_seconds, 'traditional quote end');
    return original.text.trim();
  }).join(' ');
  assert.equal(bundle.traditional.summary, sourceText);
  for (const method of [bundle.llm_extractive, bundle.llm]) {
    assert.equal(method.status, 'failed');
    assert.equal(method.summary, null);
    assert.match(method.error || '', /LLM_SUMMARY_ENDPOINT.*LLM_SUMMARY_MODEL/);
  }
  const methods = ['traditional', 'traditional_abstractive', 'llm', 'llm_extractive'] as const;
  for (const key of methods) {
    assert.equal(bundle[key].method, ['traditional', 'llm_extractive'].includes(key) ? 'extractive' : 'abstractive');
    assert.ok(bundle[key].configuration);
  }
  return {failedStages, summaryStatuses: Object.fromEntries(methods.map(key => [key, bundle[key].status]))};
}

export function verifyPilotExports({ csvText, jsonText, videoId, submissions, boundaries, agreement }: Inputs) {
  const dataset: { export_version: string; revision: string; videos: ExportVideo[] } = JSON.parse(jsonText);
  assert.equal(dataset.export_version, '1.1');
  assert.equal(dataset.revision, 'submitted');
  assert.equal(dataset.videos.length, 1);
  const [video] = dataset.videos;
  assert.equal(video.id, videoId);
  assert.equal(video.protocol_group, 'shared');
  assert.equal(video.is_vfr, true);
  assert.equal(video.frame_count, boundaries.length - 1);
  assert.equal(video.frame_count, 120, 'generated pilot has 40 slow and 80 fast frames');
  close(video.duration_seconds, boundaries[boundaries.length - 1], 'video duration');
  close(video.duration_seconds, 8, 'generated pilot duration');
  const stepsMs = boundaries.slice(1).map((t, i) => Math.round((t - boundaries[i]) * 1000));
  assert.deepEqual(stepsMs.slice(0, 40), Array(40).fill(100));
  assert.deepEqual(stepsMs.slice(40), Array(80).fill(50));
  const csv = csvRecords(csvText);
  const csvById = new Map(csv.map(row => [row.segment_id, row]));
  assert.equal(csv.length, csvById.size);
  assert.equal(csv.length, submissions.reduce((total, snapshot) => total + snapshot.segments.length, 0));
  assert.equal(video.human_annotations.length, 2);
  assert.equal(submissions.length, 2);
  assert.deepEqual(video.human_annotations.map(s => s.annotator_id).sort(), submissions.map(s => s.author_id).sort());
  for (const person of video.human_annotations) {
    const snapshot = submissions.find(s => s.author_id === person.annotator_id);
    assert.ok(snapshot && snapshot.video_id === video.id);
    assert.deepEqual(Object.keys(person).sort(), [
      'annotator_id', 'annotator_name', 'annotation_round', 'status', 'submission_version', 'video_summaries', 'segments',
    ].sort(), 'human submissions must contain only human annotation data and provenance');
    assert.equal(person.annotator_name, snapshot.author_name);
    assert.equal(person.status, snapshot.status);
    assert.equal(person.annotation_round, 1);
    assert.equal(person.submission_version, snapshot.submission_version);
    assert.deepEqual(person.video_summaries, [{summary: snapshot.summary, version: snapshot.summary_version ?? null}]);
    assert.ok(snapshot.segments.length > 0);
    assert.deepEqual(person.segments.map(s => s.id).sort(), snapshot.segments.map(s => s.id).sort());
    for (const saved of snapshot.segments) {
      const actual = person.segments.find(s => s.id === saved.id)!;
      const expected = {
        id: saved.id, title: saved.title, start_frame: saved.start_frame, end_frame: saved.end_frame,
        start_time: saved.start_time, end_time: saved.end_time, video_description: saved.description,
        audio_description: saved.audio_description,
      };
      assert.deepEqual(actual, expected);
      assert.ok(Number.isInteger(saved.start_frame) && Number.isInteger(saved.end_frame));
      assert.ok(0 <= saved.start_frame && saved.start_frame < saved.end_frame && saved.end_frame <= video.frame_count);
      close(saved.start_time, boundaries[saved.start_frame], 'saved segment start PTS');
      close(saved.end_time, boundaries[saved.end_frame], 'saved segment end PTS');
      const row = csvById.get(saved.id);
      assert.ok(row);
      assert.deepEqual([row.video_id, row.source_filename, row.annotator_id, row.annotator_name, row.segment_title,
        row.video_description, row.audio_description, row.protocol_group, row.annotation_round, row.submission_version, row.status],
        [video.id, video.source_filename, snapshot.author_id, snapshot.author_name, saved.title,
          saved.description, saved.audio_description, 'shared', '1', String(snapshot.submission_version), snapshot.status]);
      for (const key of ['start_frame', 'end_frame', 'start_time', 'end_time'] as const) {
        assert.ok(row[key].trim());
        close(Number(row[key]), saved[key], `CSV ${key}`);
      }
    }
  }
  assert.equal(agreement.video_id, video.id);
  assert.equal(agreement.protocol_group, 'shared');
  assert.equal(agreement.comparisons.length, 1);
  const [pair] = agreement.comparisons;
  const left = video.human_annotations.find(p => p.annotator_id === pair.annotator_a);
  const right = video.human_annotations.find(p => p.annotator_id === pair.annotator_b);
  assert.ok(left && right && left !== right);
  assert.deepEqual([pair.annotation_round, pair.submission_version_a, pair.submission_version_b,
    pair.segment_count_a, pair.segment_count_b], [1, left.submission_version, right.submission_version,
    left.segments.length, right.segments.length]);
  const metrics = agreementScores(left.segments, right.segments, video.frame_count);
  close(pair.mean_temporal_overlap, metrics.temporalOverlap, 'symmetric temporal overlap');
  close(pair.raw_percentage_agreement, metrics.rawFrameAgreementPercent, 'binary frame agreement');
  close(pair.cohens_kappa, metrics.cohensKappa, 'binary frame kappa');
  return {
    exportVersion: dataset.export_version, authorCount: video.human_annotations.length,
    csvSegmentCount: csv.length, displayedFrames: video.frame_count,
    frameIntervalsMs: [...new Set(stepsMs)].sort((a, b) => a - b),
    metrics, acoustics: checkAcoustics(video, boundaries), ...checkAutomatic(video),
  };
}
