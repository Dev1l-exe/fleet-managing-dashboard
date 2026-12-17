import * as RadixCheckbox from "@radix-ui/react-checkbox";
import clsx from "clsx";

export function Checkbox({
  checked,
  onCheckedChange,
  ariaLabel,
  disabled = false,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  ariaLabel?: string;
  disabled?: boolean;
}) {
  return (
    <RadixCheckbox.Root
      aria-label={ariaLabel}
      checked={checked}
      disabled={disabled}
      onCheckedChange={(value) => onCheckedChange(value === true)}
      className={clsx(
        "flex h-5 w-5 shrink-0 items-center justify-center rounded border transition",
        checked
          ? "border-accent bg-accent text-accent-fg"
          : "border-line-strong bg-surface hover:border-subtle",
        disabled && "cursor-not-allowed opacity-40",
      )}
    >
      <RadixCheckbox.Indicator>
        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={2.5}>
          <path d="M3 8.5l3 3 7-7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </RadixCheckbox.Indicator>
    </RadixCheckbox.Root>
  );
}
