import { useEffect, useState } from "react";
import AdminPage from "./pages/AdminPage";
import AnnotatorHomePage from "./pages/AnnotatorHomePage";
import LoginPage from "./pages/LoginPage";
import VideoViewer from "./features/videos/VideoViewer";
import ReviewPage from "./pages/ReviewPage";
import ResearchReports from "./features/reporting/ResearchReports";

const API_URL = import.meta.env.VITE_API_URL || "";

function App() {
  const [annotationDirty, setAnnotationDirty] = useState(false);
  const [showReviews, setShowReviews] = useState(false);
  const [showResearch, setShowResearch] = useState(false);
  const [videoId, setVideoId] = useState<string | null>(null);
  const [token, setToken] = useState(() => localStorage.getItem("access_token"));
  const [role, setRole] = useState<string | null>(null);
  const [checkingToken, setCheckingToken] = useState(Boolean(token));

  useEffect(() => {
    if (!token) {
      setCheckingToken(false);
      return;
    }
    const controller = new AbortController();
    setCheckingToken(true);
    fetch(`${API_URL}/api/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((response) => {
        if (!response.ok) throw new Error("Session expired");
        return response.json();
      })
      .then((me) => {
        setRole(me.role); 
        setCheckingToken(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        localStorage.removeItem("access_token");
        setToken(null);
        setCheckingToken(false);
      });
    return () => controller.abort();
  }, [token]);

  const signOut = () => {
    localStorage.removeItem("access_token");
    setToken(null);
    setRole(null);
    setVideoId(null);
    setShowReviews(false);
    setShowResearch(false);
  };

  if (checkingToken) return <main><p>Checking sign-in…</p></main>;

  if (!token) return <LoginPage onLogin={(newToken) => {
    setCheckingToken(true);
    setToken(newToken);
  }} />;

  if (showResearch && (role === "reviewer" || role === "administrator")) {
    return <ResearchReports token={token} onBack={() => setShowResearch(false)} onSignOut={signOut} />;
  }

  if (role === "reviewer" || (role === "administrator" && showReviews)) {
    return <ReviewPage onSignOut={signOut} onResearch={() => setShowResearch(true)}
      onBack={role === "administrator" ? () => setShowReviews(false) : undefined} />;
  }

  if (videoId) {
    return (
      <main>
        <button type="button" onClick={() => { if (!annotationDirty || window.confirm("Discard unsaved annotation changes?")) { setAnnotationDirty(false); setVideoId(null); } }}>Back to videos</button>
        <VideoViewer videoId={videoId} onDirtyChange={setAnnotationDirty} />
      </main>
    );
  }

  // annotators home page
  if (role === "annotator") {
    return (
      <AnnotatorHomePage token={token} onOpenVideo={setVideoId} onSignOut={signOut} />
    );
  }
  if (role === "administrator") {
    return <AdminPage onView={setVideoId} onSignOut={signOut} canManageProcessing
      onReview={() => setShowReviews(true)} onResearch={() => setShowResearch(true)} />;
  }
  return <main><p>Your account needs an active role to open a dashboard.</p><button onClick={signOut}>Sign out</button></main>;
}

export default App;
