import { useEffect, useState } from "preact/hooks";
import { api, ApiError } from "../api";
import { Icon } from "../icons";
import { start } from "../state";
import { initDataStale, tgInitData } from "../telegram";

/** The last 4 characters of the login code, as the bot shows them. */
const loginCode = (code: string) => code.slice(-4).toUpperCase();

export function Login() {
  const [link, setLink] = useState<{ code: string; url: string } | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [problem, setProblem] = useState("");

  async function newCode() {
    try {
      const { code, link: url } = await api<{ code: string; link: string }>("POST", "login");
      setLink({ code, url });
      setProblem("");
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "Не получилось");
    }
  }

  useEffect(() => {
    void newCode();
  }, []);

  // After the tap, ask every 2 seconds whether the bot got a "yes".
  useEffect(() => {
    if (!waiting || !link) return;
    const timer = setInterval(async () => {
      try {
        const { state } = await api<{ state: string }>("GET", `login/${link.code}`);
        if (state === "ok") {
          clearInterval(timer);
          await start();
        }
      } catch (error) {
        if (error instanceof ApiError && error.status === 410) {
          clearInterval(timer);
          setWaiting(false);
          await newCode();
        }
      }
    }, 2000);
    return () => clearInterval(timer);
  }, [waiting, link]);

  return (
    <div class="login">
      <img class="login-icon" src="./icon.svg" alt="" width={88} height={88} />
      <h1>Напоминания</h1>
      <p class="login-lead">Записать, не забыть, получить напоминание вовремя.</p>
      {tgInitData() ? (
        <p class="problem">
          {initDataStale()
            ? "Приложение открыто слишком давно — закрой его и открой заново из бота."
            : "Тебя нет в списке пользователей этого бота."}
        </p>
      ) : (
        <>
          <a
            class={`button primary big ${link ? "" : "disabled"}`}
            href={link?.url}
            target="_blank"
            rel="noopener"
            onClick={() => setWaiting(true)}
          >
            <Icon name="plane" />
            Войти через Telegram
          </a>
          <p class={`login-hint ${waiting ? "waiting" : ""}`}>
            {waiting && <span class="spinner" />}
            <span>
              {waiting
                ? "Жду подтверждения в Telegram — проверь, что код в боте такой же, нажми «✅ Войти» и возвращайся сюда."
                : "Откроется бот и спросит, ты ли это."}
            </span>
          </p>
          {/* The bot shows the same: a login link sent by someone else won't match. */}
          {link && (
            <p class="muted small">
              Код входа: <span class="login-code">{loginCode(link.code)}</span>
            </p>
          )}
        </>
      )}
      {problem && <p class="problem">{problem}</p>}
    </div>
  );
}
