import { useEffect, useState } from "preact/hooks";
import { Icon } from "../icons";
import { disablePush, enablePush, pushState, type PushState } from "../push";
import { me, showToast } from "../state";

/** The bell: reminders as notifications on this device. */
export function PushToggle() {
  const [state, setState] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void pushState().then(setState);
  }, []);
  if (!me.value?.push_key || state === null || state === "unsupported") return null;

  async function toggle() {
    if (state === "install-first") {
      alert("Чтобы получать уведомления на iPhone, открой эту страницу в Safari → «Поделиться» → «На экран «Домой»», и запусти приложение оттуда.");
      return;
    }
    if (state === "denied") {
      alert("Уведомления запрещены в настройках браузера для этого сайта. Разреши их там и нажми ещё раз.");
      return;
    }
    setBusy(true);
    try {
      const next = state === "on" ? await disablePush() : await enablePush(me.value!.push_key!);
      setState(next);
      showToast(next === "on" ? "Уведомления включены" : next === "off" ? "Уведомления выключены" : "Уведомления запрещены");
    } catch {
      showToast("Не получилось включить уведомления");
    }
    setBusy(false);
  }

  return (
    <button
      class={`icon-button ${state === "on" ? "on" : ""}`}
      onClick={toggle}
      disabled={busy}
      title={state === "on" ? "Уведомления включены" : "Включить уведомления"}
      aria-label={state === "on" ? "Выключить уведомления" : "Включить уведомления"}
    >
      <Icon name={state === "on" ? "bell" : "bellOff"} />
    </button>
  );
}
