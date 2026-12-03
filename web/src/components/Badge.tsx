import type { Status } from "../types";
import { STATUS_LABEL, level } from "../util";

export function StatusPill({ status }: { status: Status }) {
  return (
    <span className={`pill s-${status}`}>
      {status === "processing" && <span className="spin" />}
      {STATUS_LABEL[status]}
    </span>
  );
}

export function ConfBadge({ value }: { value: number | null | undefined }) {
  const l = level(value);
  return (
    <span className={`conf c-${l}`} title="Confidence">
      {value == null ? "-" : value.toFixed(2)}
    </span>
  );
}
