import clsx from "clsx";

export function ChevronIcon({ up = false, className }: { up?: boolean; className?: string }) {
  return (
    <svg
      viewBox="0 0 20 20"
      className={clsx("h-4 w-4", className)}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
    >
      <path d={up ? "M5 12l5-5 5 5" : "M5 8l5 5 5-5"} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
