import { useRef, useState } from "react";
import "../../assets/css/VideoUpload.css";

const API_URL = import.meta.env.VITE_API_URL || "";
const MAX_FILE_SIZE = 500 * 1024 * 1024;

type Props = { onUploaded: () => void };

class FilenameConflict extends Error {}

function sendUpload(file: File, title: string, group: string, token: string, keepBoth: boolean,
  onProgress: (percent: number) => void): Promise<string> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const formData = new FormData();
    formData.append("upload", file);
    formData.append("protocol_group", group);
    if (keepBoth) formData.append("filename_action", "keep_both");
    if (title.trim()) formData.append("title", title.trim());

    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)));
      }
    };
    request.onerror = () => reject(new Error("Could not reach the server."));
    request.timeout = 15 * 60 * 1000;
    request.ontimeout = () => reject(new Error("The upload timed out. Check the video list before retrying."));
    request.onload = () => {
      let data: { error?: string; filename?: string; code?: string };
      try {
        data = JSON.parse(request.responseText);
      } catch {
        reject(new Error("The server returned an invalid response."));
        return;
      }
      if (request.status === 409 && data?.code === "filename_conflict") {
        reject(new FilenameConflict("A different video already uses this filename."));
        return;
      }
      if (request.status < 200 || request.status >= 300) {
        reject(new Error(data?.error || "Video upload failed."));
        return;
      }
      if (!data?.filename) {
        reject(new Error("The server did not confirm the uploaded video."));
        return;
      }
      resolve(data.filename);
    };

    request.open("POST", `${API_URL}/api/videos/upload`);
    request.setRequestHeader("Authorization", `Bearer ${token}`);
    request.send(formData);
  });
}

function VideoUpload({ onUploaded }: Props) {
  const fileInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [group, setGroup] = useState("individual");
  const [error, setError] = useState("");
  const [successMessage, setSuccessMessage] = useState("");
  const [filenameConflict, setFilenameConflict] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState<number | null>(null);

  function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    const selectedFile = event.target.files?.[0];
    setFilenameConflict(false);
    setFile(null);
    setError("");
    setSuccessMessage("");
    setUploadPercent(null);

    if (!selectedFile) return;
    if (!/\.(mp4|mov)$/i.test(selectedFile.name)) {
      setError("Only MP4 and MOV files are supported.");
      return;
    }
    if (selectedFile.size > MAX_FILE_SIZE) {
      setError("The selected file is too large. Maximum size is 500 MB.");
      return;
    }
    setFile(selectedFile);
  }

  function clearSelection() {
    setFile(null);
    setTitle("");
    setGroup("individual");
    setFilenameConflict(false);
    setError("");
    if (fileInput.current) fileInput.current.value = "";
  }

  async function handleUpload(keepBoth = false) {
    if (!file) return;

    setIsUploading(true);
    setUploadPercent(0);
    setError("");
    setSuccessMessage("");

    const token = localStorage.getItem("access_token");
    if (!token) {
      setError("You must be logged in to upload videos.");
      setIsUploading(false);
      setUploadPercent(null);
      return;
    }

    try {
      const filename = await sendUpload(file, title, group, token, keepBoth, setUploadPercent);
      clearSelection();
      setSuccessMessage(`Video "${filename}" uploaded successfully.`);
      onUploaded();
    } catch (cause) {
      setFilenameConflict(cause instanceof FilenameConflict);
      setError(cause instanceof Error ? cause.message : "Video upload failed.");
    } finally {
      setIsUploading(false);
      setUploadPercent(null);
    }
  }

  return (
    <section>
      <h2>Upload video</h2>
      <input
        ref={fileInput}
        type="file"
        accept=".mp4,.mov"
        onChange={handleFileChange}
        disabled={isUploading}
      />
    
  {file && (
    <>
      <label>
        Video name
        <input
          type="text"
          value={title}
          maxLength={120}
          placeholder="Leave empty for filename"
          onChange={(e) => setTitle(e.target.value)}
          disabled={isUploading}
        />
      </label>
      <label>Study set
        <select value={group} onChange={(event) => setGroup(event.target.value)} disabled={isUploading}>
          <option value="individual">Individual</option>
          <option value="shared">Shared</option>
        </select>
      </label>
      <div>
        <p>Selected file: {file.name}</p>
        <p>Size: {(file.size / 1024 / 1024).toFixed(2)} MB</p>
      </div>
    </>
  )}

      {error && <p role="alert">{error}</p>}
      {successMessage && <p role="status">{successMessage}</p>}
      {isUploading && (
        <div className="upload-progress">
          <progress aria-label="Video upload progress" max={100} value={uploadPercent ?? undefined} />
          <p role="status">
            {uploadPercent === null
              ? "Uploading video…"
              : uploadPercent === 100
                ? "Upload sent. Waiting for server…"
                : `Uploading video: ${uploadPercent}%`}
          </p>
        </div>
      )}
      {filenameConflict && !isUploading ? (
        <div role="group" aria-label="Existing filename">
          <p>Keep both to save a separate copy with a new video ID. You can give it a distinct video name above.</p>
          <button type="button" onClick={clearSelection}>Skip upload</button>{" "}
          <button type="button" onClick={() => void handleUpload(true)}>Keep both</button>
        </div>
      ) : <button type="button" disabled={!file || isUploading} onClick={() => void handleUpload()}>
        {isUploading ? "Uploading..." : "Upload"}
      </button>}
    </section>
  );
}

export default VideoUpload;
