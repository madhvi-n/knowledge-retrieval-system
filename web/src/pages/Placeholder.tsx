import { useTitle } from "../title";

export function Placeholder({ title }: { title: string }) {
  useTitle(title);
  return (
    <div className="page-pad">
      <h1>{title}</h1>
      <p className="muted">This page isn't available yet.</p>
    </div>
  );
}
