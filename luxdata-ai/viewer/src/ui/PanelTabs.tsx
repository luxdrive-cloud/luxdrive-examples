import type { ReactNode } from "react";

/**
 * Switch between the two bottom-centre analysis panels.
 *
 * They share one slot because the layout has four panels already and a fifth
 * would crowd the 3D view, which is the thing the operator is actually looking
 * at. Energy and timing are both "analysis you go and read", not something that
 * has to be glanceable at all times like the alarm list.
 */
export type AnalysisTab = "energy" | "forecast" | "schematic" | "rooms";

export function PanelTabs({
  active,
  onChange,
}: {
  active: AnalysisTab;
  onChange: (tab: AnalysisTab) => void;
}): ReactNode {
  return (
    <div className="panel-tabs">
      <button
        className={active === "energy" ? "on" : ""}
        onClick={() => onChange("energy")}
      >
        에너지
      </button>
      <button
        className={active === "forecast" ? "on" : ""}
        onClick={() => onChange("forecast")}
      >
        시한
      </button>
      <button
        className={active === "schematic" ? "on" : ""}
        onClick={() => onChange("schematic")}
      >
        계통도
      </button>
      <button
        className={active === "rooms" ? "on" : ""}
        onClick={() => onChange("rooms")}
      >
        실
      </button>
    </div>
  );
}
