import { useState, type FormEvent } from "react";
import { ApiError, login } from "../api/client";
import { startSession, useSessionEnded } from "../auth/session";
import { useI18n } from "../i18n/context";

interface LoginError {
  key: "loginWrong" | "loginLocked" | "errorGeneric";
  minutes?: number;
}

function loginError(reason: unknown): LoginError {
  if (!(reason instanceof ApiError)) return { key: "errorGeneric" };
  if (reason.status === 429 && reason.retryAfter !== null) {
    return { key: "loginLocked", minutes: Math.ceil(reason.retryAfter / 60) };
  }
  // 422: too long to be a username or password at all.
  return { key: [401, 422].includes(reason.status) ? "loginWrong" : "errorGeneric" };
}

/** Shown in place of any page until someone signs in; the address is kept. */
export function LoginPage() {
  const { t } = useI18n();
  const ended = useSessionEnded();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<LoginError | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      const result = await login(username.trim(), password);
      startSession({ token: result.access_token, user: result.user });
    } catch (reason) {
      setError(loginError(reason));
      setPassword("");
      setSending(false);
    }
  }

  return (
    <section className="login">
      <h1>{t("loginTitle")}</h1>
      {ended && error === null && (
        <p className="warning" role="status">
          {t("loginEnded")}
        </p>
      )}
      <form onSubmit={(event) => void submit(event)}>
        <label htmlFor="username">{t("username")}</label>
        <input
          id="username"
          dir="ltr"
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          required
          value={username}
          onChange={(event) => setUsername(event.target.value)}
        />
        <label htmlFor="password">{t("password")}</label>
        <input
          id="password"
          type="password"
          dir="ltr"
          autoComplete="current-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        {error && (
          <p className="field-error" role="alert">
            {t(error.key, { minutes: error.minutes ?? 0 })}
          </p>
        )}
        <button type="submit" disabled={sending}>
          {t("signIn")}
        </button>
      </form>
      <p className="muted">{t("loginHelp")}</p>
    </section>
  );
}
