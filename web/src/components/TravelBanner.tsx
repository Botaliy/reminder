import { signal } from "@preact/signals";
import { deviceTz, shouldAskTz, tzLabel } from "../format";
import { Icon } from "../icons";
import { me, prefs, savePrefs, showToast } from "../state";

const DECLINED_KEY = "reminders:tz-declined";
/** Answered in this run of the app: don't ask again until the next start. */
const answered = signal(false);

function declined(): string | null {
  try {
    return localStorage.getItem(DECLINED_KEY);
  } catch {
    return null;
  }
}

/** On a trip: the phone's zone isn't the one reminders are timed in. */
export function TravelBanner() {
  const device = deviceTz();
  if (answered.value || !me.value?.id || !shouldAskTz(prefs.value?.tz, device, declined())) return null;

  async function switchTz() {
    answered.value = true;
    if (await savePrefs({ tz: device })) showToast(`Часовой пояс: ${tzLabel(device)}`);
  }

  function notNow() {
    answered.value = true;
    try {
      // The same zone won't be asked about again; another one will.
      localStorage.setItem(DECLINED_KEY, device);
    } catch {
      // Private mode: asked again next time, no harm.
    }
  }

  return (
    <div class="notice" role="status">
      <Icon name="globe" />
      <span class="notice-text">Похоже, ты в другом часовом поясе ({tzLabel(device)}). Переключить напоминания?</span>
      <span class="notice-actions">
        <button class="link" onClick={switchTz}>
          Переключить
        </button>
        <button class="link muted" onClick={notNow}>
          Не сейчас
        </button>
      </span>
    </div>
  );
}
