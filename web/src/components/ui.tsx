import type { ComponentChildren } from "preact";
import { Icon, type IconName } from "../icons";
import { me } from "../state";

/** A bottom sheet on a phone, a dialog on a wide screen. */
export function Sheet(props: { title: string; icon?: IconName; onClose: () => void; footer?: ComponentChildren; children: ComponentChildren }) {
  return (
    <div class="sheet-backdrop" onClick={(e) => e.target === e.currentTarget && props.onClose()}>
      <div class="sheet" role="dialog" aria-modal="true" aria-label={props.title}>
        <div class="sheet-head">
          <span class="grabber" aria-hidden="true" />
          <h2>
            {props.icon && <Icon name={props.icon} />}
            {props.title}
          </h2>
          <button class="icon-button" onClick={props.onClose} title="Закрыть" aria-label="Закрыть">
            <Icon name="x" />
          </button>
        </div>
        <div class="sheet-body">{props.children}</div>
        {props.footer && <div class="sheet-foot">{props.footer}</div>}
      </div>
    </div>
  );
}

/** A titled block of controls inside a sheet. */
export function Group({ icon, label, children }: { icon: IconName; label: string; children: ComponentChildren }) {
  return (
    <div class="group">
      <div class="group-title">
        <Icon name={icon} />
        {label}
      </div>
      {children}
    </div>
  );
}

export function Empty({ icon, title, children }: { icon: IconName; title: string; children?: ComponentChildren }) {
  return (
    <div class="empty">
      <span class="empty-art">
        <Icon name={icon} />
      </span>
      <p class="empty-title">{title}</p>
      {children && <p class="muted">{children}</p>}
    </div>
  );
}

/** The circle's tick, drawn when the task is done. */
export function Tick() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7 12.5l3.2 3.2L17 9" />
    </svg>
  );
}

export const isShared = (l: { members: number[]; owner_id: number }) => l.members.length > 0 || l.owner_id !== me.value?.id;

export function personName(id: number): string {
  return me.value?.people.find((p) => p.id === id)?.name ?? "?";
}
