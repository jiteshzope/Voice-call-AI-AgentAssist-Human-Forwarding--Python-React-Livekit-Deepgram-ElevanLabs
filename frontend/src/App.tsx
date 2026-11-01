import { Navigate, Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { HomePage } from "./pages/HomePage";
import { PlaceholderPage } from "./pages/PlaceholderPage";

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomePage />} />
        <Route path="admin" element={<Navigate to="/admin/login" replace />} />
        <Route path="admin/login" element={<PlaceholderPage title="Admin login" />} />
        <Route path="business" element={<Navigate to="/business/login" replace />} />
        <Route path="business/login" element={<PlaceholderPage title="Business login" />} />
        <Route path="receptionist" element={<Navigate to="/receptionist/login" replace />} />
        <Route path="receptionist/login" element={<PlaceholderPage title="Receptionist login" />} />
        <Route path="*" element={<PlaceholderPage title="Page not found" />} />
      </Route>
    </Routes>
  );
}
