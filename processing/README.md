# Processing

The main app runs `python -m processing.worker` as a Compose service. It claims
prepared uploads from PostgreSQL and starts `processing.extract` with the source
video and its displayed-frame timeline. The extractor and standalone example
both use `multimodal_processing.py`. See the [processing guide](../docs/processing.md)
for output formats, model settings and restart behavior.
