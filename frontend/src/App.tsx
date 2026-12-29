import { Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { DepartmentBoardPage } from "./pages/DepartmentBoardPage";
import { DepartmentsPage } from "./pages/DepartmentsPage";
import { ReleaseTimesPage } from "./pages/ReleaseTimesPage";
import { SearchPage } from "./pages/SearchPage";
import { TimelinePage } from "./pages/TimelinePage";

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<SearchPage />} />
        <Route path="containers/:number" element={<TimelinePage />} />
        <Route path="departments" element={<DepartmentsPage />} />
        <Route path="departments/:code" element={<DepartmentBoardPage />} />
        <Route path="release-times" element={<ReleaseTimesPage />} />
      </Route>
    </Routes>
  );
}
