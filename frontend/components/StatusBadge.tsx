const LABEL: Record<string, string> = { queued: "Queued", processing: "Processing", completed: "Completed", needs_review: "Needs review", failed: "Failed" };
export default function StatusBadge({ status }: { status: string }) {
  return <span className={`badge b-${status}`}>{LABEL[status] ?? status}</span>;
}
