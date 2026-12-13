import { usePrivacy } from "../privacy";

/** Shown on every signed-in page while the server says answers come from the offline stand-in, not a real model. */
export function StandInNotice() {
  const { stand_in_model } = usePrivacy();
  if (!stand_in_model) return null;
  return (
    <p className="standin-notice" role="status">
      <b>Answers come from a built-in stand-in, not a real model.</b> They quote passages from your documents and are
      not written by an AI, so do not rely on them as if they were.
    </p>
  );
}
