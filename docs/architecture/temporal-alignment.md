# Temporal alignment

Use actual per-frame timestamps as the shared temporal reference; nominal frame
rate alone is not sufficient for variable-frame-rate video.

The player saves the presentation timestamp of each displayed frame in seconds.
Human annotations store the selected boundaries in seconds and as a half-open
frame interval. The exclusive end can equal the video's displayed frame count.
The analysis worker reads the same timestamp map. Pose and facial-expression
samples identify the displayed frame at the sampling time. Gesture intervals
refer to the pose observations used to detect the event.

Acoustic windows and transcript intervals retain their original start and end
seconds. Their start frame is the frame displayed at the start time, and their
exclusive end frame is the first frame starting at or after the interval end.
A feature window and a human annotation can share a boundary frame on VFR media.
To retrieve the windows overlapping an annotation, use
`window.start_seconds < segment.end_time && window.end_seconds > segment.start_time`.
The analogous frame-index test selects windows that share any displayed frame.
Callers needing precise acoustic boundaries should apply the time test.

On media with a delayed first presentation timestamp, decoding against the
stored timeline preserves the delay. An acoustic interval entirely before the
first displayed frame can have an empty frame range while still occupying time.
The player regenerates older cached waveforms on first use. Previously saved ML
analysis artifacts keep their original clock and feature level until an administrator
runs a new analysis.
