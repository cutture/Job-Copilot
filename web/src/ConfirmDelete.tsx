import { useState } from "react";

// A delete button that asks once before deleting for good.
export function ConfirmDelete({
  label = "Delete",
  question,
  onConfirm,
}: {
  label?: string;
  question: string;
  onConfirm: () => void | Promise<unknown>;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking)
    return (
      <button className="btn btn-danger btn-small" onClick={() => setAsking(true)}>
        {label}
      </button>
    );
  return (
    <span role="group" aria-label={question} className="confirm-box">
      {question} This can't be undone.{" "}
      <button
        className="btn btn-danger btn-small"
        onClick={async () => {
          await onConfirm();
          setAsking(false);
        }}
      >
        Yes, delete
      </button>{" "}
      <button className="btn btn-small" onClick={() => setAsking(false)}>
        Keep it
      </button>
    </span>
  );
}
