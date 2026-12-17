import { Redirect, Route } from "react-router-dom";
import type { RouteProps } from "react-router-dom";
import { useAuthStore } from "@omarsapp/shared-stores";

interface ProtectedRouteProps extends RouteProps {
  /** Nur für die Verwaltung — normale Konten landen auf der Startseite */
  adminOnly?: boolean;
}

export function ProtectedRoute({
  children,
  adminOnly = false,
  ...rest
}: ProtectedRouteProps) {
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);
  const role = useAuthStore((s) => s.user?.role);
  const allowed = !adminOnly || role === "admin" || role === "owner";
  return (
    <Route
      {...rest}
      render={() => {
        if (!isAuthenticated) return <Redirect to="/login" />;
        return allowed ? <>{children}</> : <Redirect to="/" />;
      }}
    />
  );
}
