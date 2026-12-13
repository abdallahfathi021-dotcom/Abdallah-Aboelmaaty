import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { isValid, normalize } from "../containerNumber";
import { useI18n } from "../i18n/context";

export function SearchPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const [value, setValue] = useState("");
  const [invalid, setInvalid] = useState(false);

  function submit(event: FormEvent) {
    event.preventDefault();
    const number = normalize(value);
    if (!isValid(number)) {
      setInvalid(true);
      return;
    }
    navigate(`/containers/${number}`);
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
    </section>
  );
}
