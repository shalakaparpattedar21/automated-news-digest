import { Navigate, Route, Routes } from "react-router-dom";
import AppShell from "./components/AppShell";
import Landing from "./pages/Landing";
import OverviewPage from "./pages/Overview";
import FeedPage from "./pages/Feed";
import CategoriesPage from "./pages/Categories";
import PipelinePage from "./pages/Pipeline";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route element={<AppShell />}>
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/feed" element={<FeedPage />} />
        <Route path="/categories" element={<CategoriesPage />} />
        <Route path="/pipeline" element={<PipelinePage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
