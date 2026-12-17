FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libegl1 libgles2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY processing/requirements-ml.txt /workspace/processing/requirements-ml.txt
RUN python -m pip install --no-cache-dir -r processing/requirements-ml.txt 'psycopg[binary]>=3.2,<4.0'

ADD --checksum=sha256:59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task /opt/mediapipe/pose_landmarker_lite.task
ADD --checksum=sha256:64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task /opt/mediapipe/face_landmarker.task
ENV MEDIAPIPE_POSE_MODEL=/opt/mediapipe/pose_landmarker_lite.task \
    MEDIAPIPE_FACE_MODEL=/opt/mediapipe/face_landmarker.task

COPY backend/app/services/frame_timing.py backend/app/services/video_storage.py /workspace/backend/app/services/
COPY processing/*.py /workspace/processing/
CMD ["python", "-m", "processing.worker"]
