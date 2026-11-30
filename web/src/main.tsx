import { render } from "preact";
import { App } from "./app";
import { start } from "./state";
import { loadTelegram } from "./telegram";
import "./style.css";

async function boot() {
  const tg = await loadTelegram();
  if (tg) {
    // Telegram's own colours, so the Mini App looks like part of the chat.
    const apply = () => {
      document.documentElement.dataset.theme = tg.colorScheme;
      const p = tg.themeParams;
      const root = document.documentElement.style;
      if (p.bg_color) root.setProperty("--bg", p.secondary_bg_color ?? p.bg_color);
      if (p.bg_color) root.setProperty("--card", p.bg_color);
      if (p.text_color) root.setProperty("--text", p.text_color);
      if (p.hint_color) root.setProperty("--muted", p.hint_color);
      if (p.button_color) root.setProperty("--accent", p.button_color);
      if (p.button_text_color) root.setProperty("--accent-text", p.button_text_color);
    };
    apply();
    tg.onEvent("themeChanged", apply);
  } else if ("serviceWorker" in navigator && location.protocol === "https:") {
    void navigator.serviceWorker.register("./sw.js");
  }
  render(<App />, document.getElementById("app")!);
  await start();
}

void boot();
