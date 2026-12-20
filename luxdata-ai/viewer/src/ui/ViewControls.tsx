import { AXIS_LABEL, type Axis, type SectionState } from "../scene/section";

interface Props {
  section: SectionState;
  onSection: (next: SectionState) => void;
  xray: boolean;
  onXray: (next: boolean) => void;
  /** Paint reference geometry with its Revit material colour. */
  materialColour: boolean;
  onMaterialColour: (next: boolean) => void;
  /** Models with no material table - they stay on the discipline colour. */
  withoutMaterials: string[];
  /** Where the cut currently sits, in metres, for the operator to read. */
  cutAt: number | null;
}

/**
 * Cut the model open, or see through it.
 *
 * Two answers to two different questions. A section says "what is at this
 * height" - the plan view of a plant room you cannot otherwise get into. X-ray
 * says "where is that one machine" - it keeps the plant as context while the
 * thing you selected stays solid.
 *
 * Both are view state, so they live with the floor and system filters rather
 * than in their own panel: everything that changes what you can see is in one
 * place.
 */
export function ViewControls({
  section, onSection, xray, onXray, cutAt,
  materialColour, onMaterialColour, withoutMaterials,
}: Props) {
  const set = (patch: Partial<SectionState>) => onSection({ ...section, ...patch });

  return (
    <div className="viewctl">
      <div className="viewctl-row">
        <label className="viewctl-toggle">
          <input
            type="checkbox"
            checked={section.enabled}
            onChange={(event) => set({ enabled: event.target.checked })}
          />
          단면
        </label>
        <label className="viewctl-toggle">
          <input
            type="checkbox"
            checked={xray}
            onChange={(event) => onXray(event.target.checked)}
          />
          투시
        </label>
        <label
          className="viewctl-toggle"
          title={
            withoutMaterials.length
              ? `재료 색으로 칠합니다. ${withoutMaterials.join("·")}는 재질 없는 추출본이라 분야 색으로 남습니다.`
              : "참조 형상을 분야 색 대신 Revit 재료 색으로 칠합니다"
          }
        >
          <input
            type="checkbox"
            checked={materialColour}
            onChange={(event) => onMaterialColour(event.target.checked)}
          />
          재료 색
        </label>
      </div>

      {section.enabled && (
        <>
          <div className="viewctl-row">
            <div className="axis-pick">
              {(["x", "y", "z"] as Axis[]).map((axis) => (
                <button
                  key={axis}
                  className={section.axis === axis ? "on" : ""}
                  onClick={() => set({ axis })}
                  title={AXIS_LABEL[axis]}
                >
                  {axis.toUpperCase()}
                </button>
              ))}
            </div>
            <button
              className="axis-flip"
              onClick={() => set({ flipped: !section.flipped })}
              title="자르고 남길 쪽을 반대로"
            >
              반전
            </button>
          </div>

          <input
            className="viewctl-slider"
            type="range"
            min={0}
            max={1}
            step={0.005}
            value={section.position}
            onChange={(event) => set({ position: Number(event.target.value) })}
          />
          <div className="viewctl-readout dim">
            {AXIS_LABEL[section.axis]} · {cutAt === null ? "—" : `${cutAt.toFixed(1)} m`}
          </div>
        </>
      )}

      <p className="note compact">
        단면은 잘린 면을 막지 않습니다 — 배관이 속이 빈 것처럼 보이는 것은 정상이며,
        단면 캡은 스텐실 패스가 필요합니다. 투시는 경보·선택·분석 색상은 그대로 두고
        나머지만 흐리게 합니다.
      </p>
    </div>
  );
}
