import { NavLink, Outlet } from "react-router";
import { useI18n } from "../i18n/context";

export function Layout() {
  const { t, language, setLanguage } = useI18n();
  return (
    <>
      <header className="topbar">
        <span className="brand">{t("appTitle")}</span>
        <nav>
          <NavLink to="/" end>
            {t("navSearch")}
          </NavLink>
          <NavLink to="/departments">{t("navDepartments")}</NavLink>
        </nav>
        <button
          type="button"
          className="language"
          lang={language === "ar" ? "en" : "ar"}
          onClick={() => setLanguage(language === "ar" ? "en" : "ar")}
        >
          {t("switchLanguage")}
        </button>
      </header>
      <main>
        <Outlet />
      </main>
      <footer className="muted">{t("syntheticData")}</footer>
    </>
  );
}
