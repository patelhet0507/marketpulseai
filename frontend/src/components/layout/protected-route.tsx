import { Navigate, Outlet, useLocation } from "react-router-dom";
import { DisclaimerModal } from "@/components/auth/disclaimer-modal";
import ForbiddenPage from "@/pages/forbidden-page";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuth } from "@/lib/auth";

/** Frontend gate for UX only; the FastAPI backend enforces all permissions. */
export function ProtectedRoute({ permission }: { permission?: string }) {
  const { config, user, loading, sessionExpired, disclaimerPending, hasPermission } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="mx-auto w-full max-w-[1600px] px-4 py-6 sm:px-6">
        <Skeleton className="h-96 w-full" />
      </div>
    );
  }
  if (!user && (config?.auth_required || sessionExpired)) {
    return (
      <Navigate
        to="/login"
        state={{ from: location.pathname, expired: sessionExpired }}
        replace
      />
    );
  }
  // Mandatory SEBI disclaimer: blocks every dashboard route until the user
  // acknowledges for this login session. The backend persists the
  // acknowledgement per login family (see /auth/disclaimer/*).
  if (disclaimerPending) {
    return <DisclaimerModal />;
  }
  if (permission && !hasPermission(permission)) {
    return <ForbiddenPage requiredPermission={permission} />;
  }
  return <Outlet />;
}
