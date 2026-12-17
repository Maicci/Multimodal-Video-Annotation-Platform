# Multimodal Video Annotation Platform

This research prototype lets annotators describe what they see and hear in a video.
Reviewers compare submitted work and administrators manage assignments,
processing and research exports.

For a synthetic trial, use the [Docker test stack](test-space/README.md).
It has shared test credentials. For an authorized study on a private workstation,
follow the [installation and recovery guide](study/README.md).

## Features

- React + TypeScript frontend
- FastAPI backend
- PostgreSQL database
- Administrator, annotator and reviewer roles with separate study instructions
- Video upload and processing
- Video assignment to annotators
- Timestamp- and frame-based annotation segments
- Visual and audio descriptions
- Whole-video summaries
- Annotation submission and review
- Automatic pose, gesture, facial-expression, audio-feature and speech extraction on upload
- JSON and CSV annotation export, shared-set agreement and independent validation
- Docker-based development environment
- Automated backend tests

Start the test app and its CPU analysis worker from the repository root.

```bash
docker compose -f test-space/compose.yaml up --build
```

Sign in as the test administrator and upload an MP4 or MOV. Once the video is ready for playback, the worker analyzes it automatically. The video list shows analysis progress and offers the transcript when available. Older uploads can be analyzed from the same list. See the [local app guide](test-space/README.md) for credentials and tests, and the [processing guide](docs/processing.md) for the architecture and output formats.


## Guides and evidence

- [Administrator](docs/user-guides/administrator.md), [annotator](docs/user-guides/annotator.md) and [reviewer](docs/user-guides/reviewer.md) guides
- [API reference](docs/api/README.md) and [OpenAPI snapshot](shared/api/openapi.json)
- [Study exports and synthetic examples](docs/study-exports.md) and [processing measurements](docs/study-benchmarks.md)
- [Test commands](docs/development/testing.md) and [Sprint 5 technical report](docs/technical-report.md)
- [Eight-minute demo](docs/demo/README.md) and [offline slides](docs/demo/index.html)
