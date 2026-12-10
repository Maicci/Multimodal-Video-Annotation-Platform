# Example application

This directory contains the standalone prototype with its own API and
in-memory job queue. The [main Docker app](../test-space/README.md) uses the
same ML extractor and queues analysis automatically on upload.

From the repository root, install and launch the example backend with:

```bash
python -m pip install -e ./examples/backend
uvicorn examples.backend.app.main:app --reload
```

The FastAPI app serves the example browser UI at http://127.0.0.1:8000.
