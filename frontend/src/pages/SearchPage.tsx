import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { MATCHES_SHOWN, searchContainers } from "../api/client";
import { useApi } from "../api/useApi";
import { ErrorMessage, Loading } from "../components/Status";
import { isSearchablePart, isValid, normalize } from "../containerNumber";
import { useI18n } from "../i18n/context";

export function SearchPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  // The searched part is in the address, so going back from a container
  // returns to the list of matches.
  const [params, setParams] = useSearchParams();
  const part = normalize(params.get("q") ?? "");
  const [value, setValue] = useState(part);
  const [invalid, setInvalid] = useState(false);
  const [shownPart, setShownPart] = useState(part);
  if (shownPart !== part) {
    // Back or forward to another search: show what was searched for.
    setShownPart(part);
    setValue(part);
    setInvalid(false);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const number = normalize(value);
    if (isValid(number)) {
      navigate(`/containers/${number}`);
    } else if (isSearchablePart(number)) {
      setParams({ q: number }, { replace: number === part });
    } else {
      setInvalid(true);
    }
  }

  return (
    <section className="search">
      <h1>{t("searchTitle")}</h1>
      <p className="muted">{t("searchHelp")}</p>
      <form onSubmit={submit} noValidate>
        <label htmlFor="container-number">{t("searchLabel")}</label>
        <div className="search-row">
          <input
            id="container-number"
            dir="ltr"
            autoComplete="off"
            spellCheck={false}
            value={value}
            aria-invalid={invalid}
            aria-describedby={invalid ? "container-number-error" : undefined}
            onChange={(event) => {
              setValue(event.target.value);
              setInvalid(false);
            }}
          />
          <button type="submit">{t("searchButton")}</button>
        </div>
        {invalid && (
          <p id="container-number-error" className="field-error">
            {t("searchInvalid")}
          </p>
        )}
      </form>
      {/* The key changes on every submit, so searching again asks again. */}
      {isSearchablePart(part) && !invalid && <Matches key={location.key} part={part} />}
    </section>
  );
}

function Matches({ part }: { part: string }) {
  const { t } = useI18n();
  const [state, reload] = useApi((signal) => searchContainers(part, signal), part);

  if (state.status === "loading") return <Loading />;
  if (state.status === "error") return <ErrorMessage error={state.error} onRetry={reload} />;
  if (state.data.length === 0) {
    return <p role="status">{t("searchNoMatches", { part })}</p>;
  }
  return (
    <section aria-labelledby="matches-title">
      <h2 id="matches-title" role="status">
        {t("searchMatches", { part })}
      </h2>
      <ul className="matches">
        {state.data.slice(0, MATCHES_SHOWN).map(({ number }) => (
          <li key={number}>
            <Link to={`/containers/${number}`} className="mono" dir="ltr">
              {number}
            </Link>
          </li>
        ))}
      </ul>
      {state.data.length > MATCHES_SHOWN && (
        <p className="muted">{t("searchMore", { shown: MATCHES_SHOWN })}</p>
      )}
    </section>
  );
}
