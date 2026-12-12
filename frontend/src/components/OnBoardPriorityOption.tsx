import { useId } from "react";

import { Checkbox } from "@/components/ui/checkbox";

/** Case « écouler en priorité le produit resté à bord » d'un calcul ou d'un recalcul (RJ-03, V2I-1). */
export function OnBoardPriorityOption({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint: string;
  checked?: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  return (
    <div className="flex items-start gap-2 text-xs">
      <Checkbox
        id={id}
        className="mt-px"
        checked={checked}
        defaultChecked={checked === undefined ? true : undefined}
        disabled={disabled}
        aria-describedby={hintId}
        onCheckedChange={(value) => onChange(value === true)}
      />
      <div className="min-w-0">
        <label htmlFor={id} className="font-medium">
          {label}
        </label>
        <p id={hintId} className="text-muted-foreground">
          {hint}
        </p>
      </div>
    </div>
  );
}
