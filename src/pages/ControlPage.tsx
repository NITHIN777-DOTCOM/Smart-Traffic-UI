import { useRef } from "react";
import type { KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import { liveUi } from "../data";
import {
  useAvailableModes,
  useEvidence,
  useMode,
  useModeHistory,
  useNode,
  useStatus,
} from "../data/hooks";
import { MODE_LABEL } from "../data/labels";
import { cycleText, modeText, roundRobinCycle } from "../data/modeText";
import { formatClock } from "../data/signals";
import { MODES, type Evidence, type Mode } from "../data/types";
import "./control.css";

const timeFmt = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});
const fmtTime = (iso: string) => timeFmt.format(new Date(iso));

const HEADING: Record<Mode, string> = {
  ppo: "AI adaptive (PPO model)",
  lqf: "Longest Queue First",
  round_robin: "Round robin",
};

/** What the selected mode is doing, worded from the recorded data when there is some. */
function currentText(mode: Mode, ev: Evidence | null | undefined): string {
  if (mode === "ppo")
    return `The model picks the next green every ${ev?.runInfo.decisionIntervalS ?? 30} s from the camera feeds.`;
  if (mode === "lqf")
    return `Every ${ev?.runInfo.lqfIntervalS ?? 30} s the road with the longest queue gets green.`;
  return `Fixed cycle: ${cycleText(roundRobinCycle(ev))}.`;
}

export function ControlPage() {
  const { node } = useNode();
  const { mode, pending, error, setMode } = useMode();
  const { data: status } = useStatus();
  const { data: history } = useModeHistory();
  const { data: evidence } = useEvidence();
  const { data: available } = useAvailableModes();
  const replay = evidence !== null && evidence !== undefined;
  const placeholder = status?.placeholder === true;
  const text = modeText(evidence);
  const cycle = roundRobinCycle(evidence);
  const selected = pending ?? mode;
  const failsafe = status?.failsafe;

  return (
    <main className="page control-page">
      <div className="page-title">
        <h1>System Control</h1>
        <p>
          {replay
            ? `${node.id} · ${node.name}`
            : "Choose how the Raspberry Pi drives the junction signals."}
        </p>
      </div>

      <section aria-label="Control mode" className="card mode-card">
        <div className="mode-text">
          <span className="mode-heading">
            {mode ? HEADING[mode] : "Loading…"}
          </span>
          <span className="mode-desc">
            {pending
              ? `Switching to ${MODE_LABEL[pending]}… waiting for the current yellow and all-red clearance to finish.`
              : mode && currentText(mode, evidence)}
          </span>
          {error && <span className="error-text">Switch failed: {error}</span>}
        </div>
        <ModeSelector
          selected={selected}
          disabled={mode === null || pending !== null}
          available={available}
          text={text}
          onSelect={setMode}
        />
      </section>

      <div className="explainers">
        <ModeCard
          active={mode === "ppo"}
          title="PPO model"
          subtitle="Adaptive"
          body="Detects vehicles on each road and picks the next green. A safety check reviews every decision."
        />
        <ModeCard
          active={mode === "lqf"}
          title="Longest Queue First"
          subtitle="Rule of thumb"
          body="The road with the longest queue gets green. No model."
        />
        <ModeCard
          active={mode === "round_robin"}
          title="Round robin"
          subtitle="Fixed cycle"
          body={`${cycleText(cycle)}. No camera input is used.`}
        />
      </div>

      <section
        aria-label="Device status"
        className={`status-grid${placeholder ? " placeholder" : ""}`}
      >
        <div className="tile">
          <span className="eyebrow">{liveUi ? "Device" : "Raspberry Pi"}</span>
          <span className="tile-value">
            <span
              className={`dot dot-lg ${status?.piOnline ? "dot-green" : "dot-red"}`}
            />
            {status
              ? placeholder
                ? "Not connected"
                : status.piOnline
                  ? "Online"
                  : "Offline"
              : "—"}
          </span>
          <span className="muted tile-sub">
            {placeholder ? "Placeholder" : (status?.ip ?? "IP unknown")}
          </span>
          {!liveUi && <HardwareLink nodeId={node.id} />}
        </div>
        {!liveUi && (
          <>
            <div className="tile">
              <span className="eyebrow">Signal controller</span>
              <span className="tile-value">
                <span
                  className={`dot dot-lg ${status?.esp32 ? "dot-green" : "dot-red"}`}
                />
                {status
                  ? placeholder
                    ? "Not connected"
                    : status.esp32
                      ? "ESP32 linked"
                      : "ESP32 not linked"
                  : "—"}
              </span>
              <span className="muted tile-sub">
                {placeholder ? "Placeholder" : "Serial / Wi-Fi"}
              </span>
              <HardwareLink nodeId={node.id} />
            </div>
            <div className="tile">
              <span className="eyebrow">Fail-safe</span>
              <span className="tile-value">
                <span
                  className={`dot dot-lg ${failsafe?.active ? "dot-red" : failsafe?.applicable ? "dot-green" : "dot-muted"}`}
                />
                {!failsafe
                  ? "—"
                  : failsafe.active
                    ? "Fail-safe (all-red)"
                    : failsafe.applicable
                      ? "Off"
                      : "n/a"}
              </span>
              <span className="muted tile-sub">
                {failsafe && !failsafe.applicable
                  ? `Fail-safe: ${failsafe.reason}`
                  : (failsafe?.reason ??
                    "All arms red if the controller loses contact")}
              </span>
              <HardwareLink nodeId={node.id} />
            </div>
          </>
        )}
        <div className="tile">
          <span className="eyebrow">Cameras</span>
          <span className="tile-value num">
            {status
              ? (status.camerasLabel ?? `${status.cameras} cameras`)
              : "—"}
          </span>
          <span className="muted tile-sub">
            {liveUi
              ? `${formatClock(evidence?.runInfo.clipS ?? 600)} video clips, looped`
              : replay
                ? `Recorded ${formatClock(evidence.runInfo.clipS)} clips`
                : "Live feeds"}
            {placeholder ? " · placeholder" : ""}
          </span>
        </div>
        <div className="tile">
          <span className="eyebrow">Last switched</span>
          <span className="tile-value num">
            {status?.lastSwitch ? fmtTime(status.lastSwitch.at) : "—"}
          </span>
          <span className="muted tile-sub">
            {status?.lastSwitch
              ? `${MODE_LABEL[status.lastSwitch.from]} → ${MODE_LABEL[status.lastSwitch.to]}`
              : "No switches yet"}
          </span>
        </div>
      </section>

      <section aria-label="Mode history" className="card history">
        <h2>Recent mode changes</h2>
        <ul className="history-list">
          {(history ?? []).map((h) => (
            <li key={h.at + h.to}>
              <span className="muted num">{fmtTime(h.at)}</span>
              <span>
                {h.from
                  ? `${MODE_LABEL[h.from]} → ${MODE_LABEL[h.to]}`
                  : `Started in ${MODE_LABEL[h.to]}`}
              </span>
              <span className="muted">{h.source}</span>
            </li>
          ))}
        </ul>
        <p className="muted note">
          A switch takes effect once the current yellow and all-red clearance
          finishes.
        </p>
      </section>
    </main>
  );
}

interface SelectorProps {
  selected: Mode | null;
  disabled: boolean;
  available: Record<Mode, boolean> | null;
  text: ReturnType<typeof modeText>;
  onSelect: (m: Mode) => void;
}

/** Segmented PPO | LQF | Round robin selector: a radio group, arrow keys move between options. */
function ModeSelector({
  selected,
  disabled,
  available,
  text,
  onSelect,
}: SelectorProps) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const usable = MODES.filter((m) => available?.[m] !== false);

  const onKey = (e: KeyboardEvent<HTMLButtonElement>, m: Mode) => {
    const step =
      e.key === "ArrowRight" || e.key === "ArrowDown"
        ? 1
        : e.key === "ArrowLeft" || e.key === "ArrowUp"
          ? -1
          : 0;
    if (!step || disabled) return;
    e.preventDefault();
    const i = usable.indexOf(m);
    const next = usable[(i + step + usable.length) % usable.length];
    refs.current[next]?.focus();
    onSelect(next);
  };

  return (
    <div role="radiogroup" aria-label="Control mode" className="mode-selector">
      {MODES.map((m) => {
        const off = available?.[m] === false;
        const checked = selected === m;
        return (
          <button
            key={m}
            ref={(el) => {
              refs.current[m] = el;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            tabIndex={checked || (!selected && m === "ppo") ? 0 : -1}
            disabled={disabled || off}
            className={`mode-option${checked ? " selected" : ""}`}
            onClick={() => onSelect(m)}
            onKeyDown={(e) => onKey(e, m)}
          >
            <span className="mode-option-label">{MODE_LABEL[m]}</span>
            <span className="mode-option-line">
              {off ? "no recorded run yet" : text[m].line}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function ModeCard(props: {
  active: boolean;
  title: string;
  subtitle: string;
  body: string;
  note?: string;
  assumed?: boolean;
}) {
  return (
    <article className={`card mode-explainer${props.active ? " active" : ""}`}>
      <div className="explainer-head">
        <h2>{props.title}</h2>
        {props.active ? (
          <span className="pill pill-accent">Active</span>
        ) : (
          <span className="pill muted">Standby</span>
        )}
      </div>
      <span className="explainer-sub">{props.subtitle}</span>
      <p className="muted">{props.body}</p>
      {props.note &&
        (props.assumed ? (
          <span className="pill assumed-pill">{props.note}</span>
        ) : (
          <span className="muted note">{props.note}</span>
        ))}
    </article>
  );
}

/** The device tiles lead to the Hardware page, where the Pi, the ESP32 and the fail-safe are simulated. */
function HardwareLink({ nodeId }: { nodeId: string }) {
  return (
    <Link to={`/node/${nodeId}/hardware`} className="tile-link">
      See it on the simulated hardware →
    </Link>
  );
}
