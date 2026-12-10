# Multimodal Video Annotation Platform

This repository contains a Python-based research prototype for a browser-driven multimodal video annotation system.

To try the current frontend and backend together, use the Docker setup in
[`test-space/README.md`](test-space/README.md).

## Features

- React + TypeScript frontend
- FastAPI backend
- PostgreSQL database
- Administrator and annotator roles
- Video upload and processing
- Video assignment to annotators
- Timestamp- and frame-based annotation segments
- Visual and audio descriptions
- Whole-video summaries
- Annotation submission and review
- Automatic pose, gesture, facial-expression, audio-feature and speech extraction on upload
- JSON and CSV annotation export
- Docker-based development environment
- Automated backend tests

Start the main app and its CPU analysis worker from the repository root.

```bash
docker compose -f test-space/compose.yaml up --build
```

Sign in as the test administrator and upload an MP4 or MOV. Once the video is ready for playback, the worker analyzes it automatically. The video list shows analysis progress and offers the transcript when available. Older uploads can be analyzed from the same list. See the [local app guide](test-space/README.md) for credentials and tests, and the [processing guide](docs/processing.md) for the architecture and output formats.


This platform is under development.
