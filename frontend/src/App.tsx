import { Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { AuditPage } from "./pages/AuditPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { BatchPage } from "./pages/BatchPage";
import { ComparisonPage } from "./pages/ComparisonPage";
import { EditorPage } from "./pages/EditorPage";
import { FlowsPage } from "./pages/FlowsPage";
import { HomePage } from "./pages/HomePage";
import { KnowledgePage } from "./pages/KnowledgePage";
import { RunDetailPage } from "./pages/RunDetailPage";
import { RunsPage } from "./pages/RunsPage";
import { SchedulesPage } from "./pages/SchedulesPage";
import { TestsPage } from "./pages/TestsPage";

function NotFound() {
  return (
    <section className="page">
      <h1>找不到這個頁面</h1>
      <p className="lede">網址可能打錯了，請從左側選單重新選擇。</p>
    </section>
  );
}

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        <Route path="flows" element={<FlowsPage />} />
        <Route path="flows/:id" element={<EditorPage />} />
        <Route path="runs" element={<RunsPage />} />
        <Route path="runs/:id" element={<RunDetailPage />} />
        <Route path="batches/:id" element={<BatchPage />} />
        <Route path="knowledge" element={<KnowledgePage />} />
        <Route path="schedules" element={<SchedulesPage />} />
        <Route path="audit" element={<AuditPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="tests" element={<TestsPage />} />
        <Route path="comparisons/:id" element={<ComparisonPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
