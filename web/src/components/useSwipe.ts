import { useEffect, useRef, useState } from "preact/hooks";
import { haptic } from "../telegram";

/** Letting go past this many px (or a third of the row, if less) acts. */
const FIRE_AT = 72;
/** How far the finger goes before the gesture picks an axis. */
const SLOP = 8;
/** A touch this close to the screen's side is the system's back gesture. */
const EDGE = 20;
/** No action that way: the row gives a little, then springs back. */
const RESIST = 0.25;
const RESIST_MAX = 24;
const SETTLE_MS = 180;
/** The click a drag may leave behind comes right after the finger lifts. */
const SWALLOW_MS = 400;

/** Which way the row moved: "right" uncovers the left side. */
export type Side = "right" | "left";

export function fireAt(width: number): number {
  return Math.min(FIRE_AT, width / 3);
}

/** null: too little movement to tell yet. */
export function axisOf(dx: number, dy: number): "x" | "y" | null {
  if (Math.abs(dx) < SLOP && Math.abs(dy) < SLOP) return null;
  return Math.abs(dx) > Math.abs(dy) ? "x" : "y";
}

export function nearEdge(x: number, screen: number): boolean {
  return x < EDGE || x > screen - EDGE;
}

/** Where the row sits for a finger dx px from where it started. */
export function drag(dx: number, width: number, canLeft: boolean): { offset: number; side: Side | null; armed: boolean } {
  if (dx < 0 && !canLeft) return { offset: Math.max(dx * RESIST, -RESIST_MAX), side: null, armed: false };
  const offset = Math.max(-width, Math.min(width, dx));
  return { offset, side: offset > 0 ? "right" : offset < 0 ? "left" : null, armed: Math.abs(offset) >= fireAt(width) };
}

type Gesture = { id: number; x: number; y: number; width: number; axis: "x" | "y" | null; dx: number };

/** A horizontal swipe on a row, touch only: the row's content follows the
 * finger, and letting go far enough runs onRight / onLeft. Mouse and pen
 * are left alone. */
export function useSwipe({ onRight, onLeft, disabled }: { onRight: () => void; onLeft: (() => void) | null; disabled?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const [side, setSide] = useState<Side | null>(null);
  const [armed, setArmed] = useState(false);
  const gesture = useRef<Gesture | null>(null);
  const shown = useRef<{ side: Side | null; armed: boolean }>({ side: null, armed: false });
  const swallowUntil = useRef(0);
  const settleTimer = useRef<number | undefined>(undefined);

  useEffect(() => () => clearTimeout(settleTimer.current), []);

  function show(nextSide: Side | null, nextArmed: boolean) {
    if (nextArmed && !shown.current.armed) haptic("light");
    shown.current = { side: nextSide, armed: nextArmed };
    setSide(nextSide);
    setArmed(nextArmed);
  }

  // Straight to the DOM: a re-render per frame isn't needed to move one box.
  function move(offset: number, animate: boolean) {
    const el = ref.current;
    if (!el) return;
    el.style.transition = animate ? `transform ${SETTLE_MS}ms var(--ease)` : "none";
    el.style.transform = offset ? `translateX(${offset}px)` : "";
  }

  function settle() {
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    move(0, !still);
    clearTimeout(settleTimer.current);
    settleTimer.current = window.setTimeout(
      () => {
        if (ref.current) ref.current.style.transition = "";
        show(null, false);
      },
      still ? 0 : SETTLE_MS,
    );
  }

  function onPointerDown(e: PointerEvent) {
    swallowUntil.current = 0;
    if (e.pointerType !== "touch" || disabled || gesture.current || !ref.current) return;
    if (nearEdge(e.clientX, window.innerWidth)) return;
    gesture.current = { id: e.pointerId, x: e.clientX, y: e.clientY, width: ref.current.offsetWidth, axis: null, dx: 0 };
  }

  function onPointerMove(e: PointerEvent) {
    const g = gesture.current;
    if (!g || e.pointerId !== g.id) return;
    const dx = e.clientX - g.x;
    if (g.axis === null) {
      g.axis = axisOf(dx, e.clientY - g.y);
      if (g.axis === null) return;
      if (g.axis === "y") {
        // A scroll: the browser's, not ours.
        gesture.current = null;
        return;
      }
      clearTimeout(settleTimer.current);
      try {
        (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      } catch {
        // The pointer may already be gone; the drag still works while it's over the row.
      }
    }
    g.dx = dx;
    const d = drag(dx, g.width, onLeft !== null);
    move(d.offset, false);
    if (d.side !== shown.current.side || d.armed !== shown.current.armed) show(d.side, d.armed);
  }

  function onPointerUp(e: PointerEvent) {
    const g = gesture.current;
    if (!g || e.pointerId !== g.id) return;
    gesture.current = null;
    if (g.axis !== "x") return;
    swallowUntil.current = performance.now() + SWALLOW_MS;
    const d = drag(g.dx, g.width, onLeft !== null);
    settle();
    if (d.armed) (d.side === "right" ? onRight : onLeft)?.();
  }

  function onPointerCancel(e: PointerEvent) {
    const g = gesture.current;
    if (!g || e.pointerId !== g.id) return;
    gesture.current = null;
    if (g.axis === "x") settle();
  }

  // A drag must not also open the editor.
  function onClickCapture(e: MouseEvent) {
    if (performance.now() < swallowUntil.current) {
      e.preventDefault();
      e.stopPropagation();
      swallowUntil.current = 0;
    }
  }

  return { ref, side, armed, handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel, onClickCapture } };
}
