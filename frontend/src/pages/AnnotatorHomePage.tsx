import AssignmentList from "../features/assignments/AssignmentList";
import RoleInstructions from "../features/RoleInstructions";

interface Props {
  token: string;
  onOpenVideo: (videoId: string) => void;
  onSignOut: () => void;
}

export default function AnnotatorHomePage({ token, onOpenVideo, onSignOut }: Props) {
  return (
    <main>
      <button type="button" onClick={onSignOut}>Sign out</button>
      <RoleInstructions role="annotator" />
      <AssignmentList token={token} onOpenVideo={onOpenVideo} />
    </main>
  );
}
