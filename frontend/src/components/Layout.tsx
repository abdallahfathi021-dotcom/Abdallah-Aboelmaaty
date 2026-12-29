import { NavLink, Outlet, useNavigate } from "react-router";
import { logout } from "../api/client";
import { clearSession, seesReports, useSession } from "../auth/session";
import { useI18n } from "../i18n/context";
import { LoginPage } from "../pages/LoginPage";

export function Layout() {
  const { t, language, setLanguage } = useI18n();
  const session = useSession();
  const navigate = useNavigate();

  function signOut() {
    if (!session) return;
    // Forgotten here at once, whether or not the server can be reached. If it
    // cannot, the token still expires by itself.
    logout(session.token).catch(() => undefined);
    clearSession();
    // The next person on this computer starts from the first page.
    void navigate("/");
  }

  return (
    <>
      <header className="topbar">
        <span className="brand">{t("appTitle")}</span>
        <nav>
          {session && (
            <>
              <NavLink to="/" end>
                {t("navSearch")}
              </NavLink>
              {session.user.department_code && (
                <NavLink to={`/departments/${session.user.department_code}`}>
                  {t("navMyDepartment")}
                </NavLink>
              )}
              <NavLink to="/departments" end={session.user.department_code !== null}>
                {t("navDepartments")}
              </NavLink>
              {seesReports(session.user) && (
                <NavLink to="/release-times">{t("navReleaseTimes")}</NavLink>
              )}
            </>
          )}
        </nav>
        {session && (
          <>
            <bdi className="muted">{session.user.full_name ?? session.user.username}</bdi>
            <button type="button" className="secondary" onClick={signOut}>
              {t("signOut")}
            </button>
          </>
        )}
        <button
          type="button"
          className="secondary"
          lang={language === "ar" ? "en" : "ar"}
          onClick={() => setLanguage(language === "ar" ? "en" : "ar")}
        >
          {t("switchLanguage")}
        </button>
      </header>
      <main>{session ? <Outlet /> : <LoginPage />}</main>
      <footer className="muted">{t("syntheticData")}</footer>
    </>
  );
}
